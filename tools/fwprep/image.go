// SPDX-License-Identifier: GPL-3.0-or-later

package main

import (
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"encoding/binary"
	"runtime"
	"strings"
	"sync"
	"sync/atomic"

	apfs "github.com/blacktop/go-apfs"
	"github.com/blacktop/go-apfs/types"

	"idroid/tools/fwprep/aea"
)

// image is an APFS image open for reading: a plain one, or an AEA archive of one,
// decrypted as it is read (with the key from Apple's key server). Its source allows
// concurrent reads; an apfs.Reader does not, so each goroutine takes one of its own.
type image struct {
	path    string
	file    *os.File
	source  io.ReaderAt
	size    int64
	alts    []imagePart // a UDIF's other partitions, each its own address space
	gptNote string      // what the partition table looked like, for a failed open
}

type imagePart struct {
	source io.ReaderAt
	size   int64
}

// workers is how many files are unpacked at once: one a processor.
var workers = runtime.NumCPU()

func openImage(path string) (*image, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	info, err := f.Stat()
	if err != nil {
		f.Close()
		return nil, err
	}
	img, err := openImageSource(path, f, info.Size())
	if err != nil {
		f.Close()
		return nil, err
	}
	img.file = f
	return img, nil
}

func openImageSource(path string, source io.ReaderAt, size int64) (*image, error) {
	img := &image{path: path, source: source, size: size}
	magic := make([]byte, 4)
	if _, err := source.ReadAt(magic, 0); err == nil && string(magic) == "AEA1" {
		key, err := archiveKey(source, size, path+".key")
		if err != nil {
			return nil, err
		}
		r, err := aea.NewReader(source, size, key, (workers*8+32)<<20)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
		img.source, img.size = r, r.Size()
	}
	// iOS 16's members are UDIF disk images: one per partition, the first the largest.
	if isUDIF(source, img.size) {
		parts, err := openUDIF(source, img.size)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", path, err)
		}
		for _, part := range parts {
			img.alts = append(img.alts, imagePart{part, part.Size()})
		}
		img.source, img.size = parts[0], parts[0].Size()
		img.alts = img.alts[1:]
	}
	return img, nil
}

func (img *image) reader() (*apfs.Reader, error) {
	var first error
	// A UDIF's partitions are separate address spaces: try each whole.
	for _, part := range img.alts {
		r, err := apfs.OpenReader(part.source, part.size)
		if err == nil {
			return r, nil
		}
		if first == nil {
			first = err
		}
	}
	for _, off := range img.containers() {
		src, size := img.source, img.size
		if off > 0 {
			src, size = io.NewSectionReader(img.source, off, img.size-off), img.size-off
		}
		r, err := apfs.OpenReader(src, size)
		if err == nil {
			return r, nil
		}
		if first == nil {
			first = err
		}
	}
	head := make([]byte, 64)
	img.source.ReadAt(head, 0)
	var at512, at1024 [64]byte
	img.source.ReadAt(at512[:], 512)
	img.source.ReadAt(at1024[:], 1024)
	note := ""
	if u, ok := img.source.(*udifReader); ok {
		note = u.describe()
	}
	return nil, fmt.Errorf("%s: %w (first bytes %x, at 512 %x, at 1024 %x, APFS containers at %v; %s; %s)",
		img.path, first, head, at512, at1024, img.containers(), img.gptNote, note)
}

// containers is where an APFS superblock ('NXSB' 32 bytes in) may start: 0 for a bare
// container, and anywhere a disk image (GPT and its partition) puts one in the first 32 MiB.
func (img *image) containers() []int64 {
	seen := map[int64]bool{0: true}
	out := []int64{0}
	const scan = 32 << 20
	buf := make([]byte, 1<<20)
	for off := int64(0); off < scan && off < img.size; off += int64(len(buf)) {
		n, _ := img.source.ReadAt(buf, off)
		if n < 36 {
			break
		}
		for i := 0; i+36 <= n; i += 512 {
			if string(buf[i+32:i+36]) != "NXSB" {
				continue
			}
			if at := off + int64(i); !seen[at] {
				seen[at] = true
				out = append(out, at)
			}
		}
	}
	if parts, note := img.gpt(); len(note) > 0 {
		img.gptNote = note
		for _, at := range parts {
			if !seen[at] {
				seen[at] = true
				out = append(out, at)
			}
		}
	}
	return out
}

// gptPartitions is where a GPT disk image says its partitions start: the APFS container of
// an iOS 16 System image is one of them, the disk's own first block being just the header.
func (img *image) gptPartitions() []int64 {
	out, _ := img.gpt()
	return out
}

// gpt reads the partition table, if the image has one, and says what it found when it could
// not. A disk image keeps its header in the second sector; a partition image (iOS 16's
// System volume) in the first, where currentLBA says which sector the file starts at.
func (img *image) gpt() ([]int64, string) {
	var note string
	for _, header := range []int64{512, 0} {
		var hdr [92]byte
		if _, err := img.source.ReadAt(hdr[:], header); err != nil || string(hdr[:8]) != "EFI PART" {
			continue
		}
		current := int64(binary.LittleEndian.Uint64(hdr[24:]))
		entryLBA := int64(binary.LittleEndian.Uint64(hdr[72:]))
		count := int64(binary.LittleEndian.Uint32(hdr[80:]))
		size := int64(binary.LittleEndian.Uint32(hdr[84:]))
		note = fmt.Sprintf("GPT header at %d: current LBA %d, table at %d, %d entries of %d", header, current, entryLBA, count, size)
		if count <= 0 || count > 256 || size < 128 || size > 4096 || entryLBA <= 0 {
			continue
		}
		// The header's currentLBA is not always what the file agrees with (iOS 16's System
		// image says 1 in its first sector), so try each reading of where LBA 0 is and keep
		// the first that yields plausible partitions.
		for _, base := range []int64{header - current*512, 0, header} {
			at := base + entryLBA*512
			if at < 0 || at >= img.size {
				continue
			}
			table := make([]byte, count*size)
			if _, err := img.source.ReadAt(table, at); err != nil {
				continue
			}
			var out []int64
			for i := int64(0); i < count; i++ {
				e := table[i*size:]
				first := int64(binary.LittleEndian.Uint64(e[32:]))
				last := int64(binary.LittleEndian.Uint64(e[40:]))
				if first > 0 && last > first && first*512 < img.size {
					out = append(out, base+first*512)
				}
			}
			if len(out) > 0 {
				return out, note + fmt.Sprintf(" (table read from %d)", at)
			}
		}
		note += " (every reading of the table was empty)"
		continue
	}
	return nil, note
}

func (img *image) Close() error {
	if img.file != nil {
		return img.file.Close()
	}
	return nil
}

// archiveKey is the symmetric key of an AEA archive: unwrapped with the private key that
// Apple's key server publishes at the URL in the archive's metadata. The private key (a
// PEM, public like the URL) is kept in keyFile and taken from there when it is: a second
// try needs no network, nor one that has none (an app in the background on Android).
func archiveKey(f io.ReaderAt, size int64, keyFile string) ([]byte, error) {
	md, err := aea.ReadMetadata(f, size)
	if err != nil {
		return nil, err
	}
	if pem, err := os.ReadFile(keyFile); err == nil && len(pem) > 0 {
		if key, err := md.SymmetricKey(pem); err == nil {
			return key, nil
		}
	}
	keys, err := md.GetPrivateKey(nil)
	if err != nil {
		return nil, err
	}
	for _, pem := range keys {
		key, err := md.SymmetricKey(pem)
		if err != nil {
			return nil, err
		}
		os.WriteFile(keyFile, pem, 0o600) // a cache: without it, the next try fetches again
		return key, nil
	}
	return nil, fmt.Errorf("no private key for the archive")
}

func ls(args []string) error {
	if len(args) < 1 {
		usage()
	}
	img, err := openImage(args[0])
	if err != nil {
		return err
	}
	defer img.Close()
	r, err := img.reader()
	if err != nil {
		return err
	}
	path := ""
	if len(args) > 1 {
		path = args[1]
	}
	dir, err := r.Lookup(path)
	if err != nil {
		return err
	}
	entries, err := r.ReadDirID(dir.ID)
	if err != nil {
		return err
	}
	for _, e := range entries {
		f, err := r.OpenFileID(e.ID)
		if err != nil {
			fmt.Printf("?          %12s %s (%v)\n", "", e.Name, err)
			continue
		}
		fmt.Printf("%-11v %12d %s\n", f.Mode, f.Size, e.Name)
	}
	return nil
}

// Extraction ----------------------------------------------------------------------------

// One goroutine walks the tree (directories, symbolic links, the list of files) and hands
// the files, in the image's order, to `workers` goroutines that unpack them; hard links
// and the directories' modes come last, once every file is there.

type fileJob struct {
	id        uint64
	path, rel string
}

type extractor struct {
	img   *image
	skip  func(rel string) bool
	jobs  chan fileJob
	first map[uint64]string // a file's first path, for its other names (hard links)
	links [][2]string       // [first path, other path]
	dirs  []dirMode         // in walk order: set backwards, children before parents
	files atomic.Int64
	bytes atomic.Int64
}

type dirMode struct {
	path string
	mode fs.FileMode
}

// extract copies the tree under `from` (a path in the image) into dest, with the files'
// permission bits, symbolic links and hard links. skip leaves out paths (relative to
// `from`) it is true for.
func extract(img *image, from, dest string, skip func(string) bool, progress func(files, bytes int64)) error {
	walker, err := img.reader()
	if err != nil {
		return err
	}
	top, err := walker.Lookup(from)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(dest, 0o755); err != nil {
		return err
	}
	e := &extractor{img: img, skip: skip, jobs: make(chan fileJob, 4096), first: map[uint64]string{}}
	done := make(chan struct{})
	if progress != nil {
		go func() {
			for {
				select {
				case <-done:
					return
				case <-tick():
					progress(e.files.Load(), e.bytes.Load())
				}
			}
		}()
	}

	var wg sync.WaitGroup
	var failOnce sync.Once
	var failure error
	stop := make(chan struct{})
	fail := func(err error) {
		failOnce.Do(func() {
			failure = err
			close(stop)
		})
	}
	for i := 0; i < workers; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			r, err := img.reader()
			if err != nil {
				fail(err)
				return
			}
			buf := make([]byte, 1<<20)
			for job := range e.jobs {
				select {
				case <-stop:
					continue // drain
				default:
				}
				if err := e.file(r, buf, job); err != nil {
					fail(err)
				}
			}
		}()
	}
	walkErr := e.dir(walker, top.ID, dest, "", stop)
	close(e.jobs)
	wg.Wait()
	if walkErr != nil && failure == nil {
		failure = walkErr
	}
	if failure == nil {
		failure = e.finish()
	}
	close(done)
	if progress != nil {
		progress(e.files.Load(), e.bytes.Load())
	}
	return failure
}

func (e *extractor) dir(r *apfs.Reader, id uint64, dest, rel string, stop <-chan struct{}) error {
	select {
	case <-stop:
		return nil // a worker failed: extract reports its error
	default:
	}
	entries, err := r.ReadDirID(id)
	if err != nil {
		return fmt.Errorf("%s: %w", rel, err)
	}
	for _, ent := range entries {
		childRel := ent.Name
		if rel != "" {
			childRel = rel + "/" + ent.Name
		}
		if e.skip != nil && e.skip(childRel) {
			continue
		}
		if strings.ContainsAny(ent.Name, "/\x00") || ent.Name == "." || ent.Name == ".." {
			return fmt.Errorf("unsafe name %q in %s", ent.Name, rel)
		}
		path := filepath.Join(dest, ent.Name)
		switch ent.Type {
		case uint16(types.DT_DIR):
			f, err := r.OpenFileID(ent.ID)
			if err != nil {
				return fmt.Errorf("%s: %w", childRel, err)
			}
			if err := os.Mkdir(path, 0o755); err != nil && !os.IsExist(err) {
				return err
			}
			e.dirs = append(e.dirs, dirMode{path, unixMode(f.Mode) | 0o700})
			if err := e.dir(r, ent.ID, path, childRel, stop); err != nil {
				return err
			}
		case uint16(types.DT_LNK):
			target, err := r.Readlink(ent.ID)
			if err != nil {
				return fmt.Errorf("%s: %w", childRel, err)
			}
			os.Remove(path)
			if err := os.Symlink(target, path); err != nil {
				return err
			}
		case uint16(types.DT_REG):
			if first, ok := e.first[ent.ID]; ok {
				e.links = append(e.links, [2]string{first, path})
				continue
			}
			e.first[ent.ID] = path
			select {
			case e.jobs <- fileJob{ent.ID, path, childRel}:
			case <-stop:
				return nil
			}
		default:
			// Devices, sockets, pipes: none belong in a root that is a host directory.
		}
	}
	return nil
}

func (e *extractor) file(r *apfs.Reader, buf []byte, job fileJob) error {
	f, err := r.OpenFileID(job.id)
	if err != nil {
		return fmt.Errorf("%s: %w", job.rel, err)
	}
	out, err := os.OpenFile(job.path, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	for off := int64(0); off < f.Size; {
		n := min(int64(len(buf)), f.Size-off)
		if _, err := f.ReadAt(buf[:n], off); err != nil && err != io.EOF {
			out.Close()
			return fmt.Errorf("%s: %w", job.rel, err)
		}
		if _, err := out.Write(buf[:n]); err != nil {
			out.Close()
			return err
		}
		off += n
		e.bytes.Add(n)
	}
	if err := out.Close(); err != nil {
		return err
	}
	if err := os.Chmod(job.path, unixMode(f.Mode)|0o600); err != nil {
		return err
	}
	e.files.Add(1)
	return nil
}

// finish makes the hard links (copies where the system refuses them: an app may not make
// them on Android, SELinux) and gives the directories their modes, after their contents:
// a directory without write permission is still filled.
func (e *extractor) finish() error {
	for _, l := range e.links {
		os.Remove(l[1])
		if err := os.Link(l[0], l[1]); err != nil {
			if err := copyFile(l[0], l[1]); err != nil {
				return err
			}
		}
	}
	for i := len(e.dirs) - 1; i >= 0; i-- {
		if err := os.Chmod(e.dirs[i].path, e.dirs[i].mode); err != nil {
			return err
		}
	}
	return nil
}

// unixMode keeps the permission bits; set-id bits mean nothing to the host's file system.
func unixMode(m fs.FileMode) fs.FileMode {
	return m.Perm() | (m & fs.ModeSticky)
}

func extractCmd(args []string) error {
	if len(args) < 2 {
		usage()
	}
	img, err := openImage(args[0])
	if err != nil {
		return err
	}
	defer img.Close()
	from := ""
	if len(args) > 2 {
		from = args[2]
	}
	return extract(img, from, args[1], nil, func(files, bytes int64) {
		fmt.Printf("progress %d files %d bytes\n", files, bytes)
	})
}

func decryptCmd(args []string) error {
	if len(args) != 2 {
		usage()
	}
	f, err := os.Open(args[0])
	if err != nil {
		return err
	}
	info, err := f.Stat()
	if err != nil {
		return err
	}
	key, err := archiveKey(f, info.Size(), args[0]+".key")
	f.Close()
	if err != nil {
		return err
	}
	return aea.Decrypt(args[0], args[1], key)
}

func copyFile(from, to string) error {
	in, err := os.Open(from)
	if err != nil {
		return err
	}
	defer in.Close()
	info, err := in.Stat()
	if err != nil {
		return err
	}
	out, err := os.OpenFile(to, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, info.Mode().Perm()|0o600)
	if err != nil {
		return err
	}
	if _, err := io.Copy(out, in); err != nil {
		out.Close()
		return err
	}
	if err := out.Close(); err != nil {
		return err
	}
	return os.Chmod(to, info.Mode().Perm())
}
