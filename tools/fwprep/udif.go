// SPDX-License-Identifier: GPL-3.0-or-later

package main

import (
	"bytes"
	"compress/bzip2"
	"compress/zlib"
	"encoding/base64"
	"encoding/binary"
	"encoding/xml"
	"fmt"
	"io"
	"sort"
	"strings"
	"sync"

	"github.com/blacktop/lzfse-cgo"
)

// A UDIF disk image (.dmg): iOS 16's System member is one, where iOS 27's AEA archives hold
// a raw APFS container. The image is a data fork cut into blocks by an XML plist in the
// resource fork; each BLKX table says, per block, what it is (zero fill, raw, zlib, bzip2 or
// LZFSE) and where it sits. udifReader decodes a block at a time, so a 4.7 GB member is never
// held whole, and fwprep's APFS reader sees a flat image.

const (
	udifZero  = 0x00000000
	udifRaw   = 0x00000001
	udifZlib  = 0x80000005
	udifBzip2 = 0x80000006
	udifLZFSE = 0x80000007
	udifSkip  = 0x7ffffffe // a comment, no blocks
	udifLast  = 0xffffffff

	// BLKX tables put their 40-byte descriptors after a 204-byte header ('mish' and its
	// checksum), not 200: the last four bytes are the padding before the first descriptor.
	udifBLKXHeader = 204
)

type udifChunk struct {
	typ         uint32
	out, outLen int64 // where the decoded bytes go
	in, inLen   int64 // where the encoded bytes are
}

type udifReader struct {
	src    io.ReaderAt
	size   int64
	chunks []udifChunk

	mu    sync.Mutex
	cache map[int][]byte

	note string // the BLKX header, for a failed open
}

func isUDIF(src io.ReaderAt, size int64) bool {
	if size < 512 {
		return false
	}
	var tail [4]byte
	if _, err := src.ReadAt(tail[:], size-512); err != nil {
		return false
	}
	return string(tail[:]) == "koly"
}

// openUDIF decodes a UDIF image into its partitions: each BLKX table is one, and their
// sector numbers are relative to it (every table starts at 0), so they cannot share an
// address space. The caller opens the one that holds an APFS container.
func openUDIF(src io.ReaderAt, size int64) ([]*udifReader, error) {
	trailer := make([]byte, 512)
	if _, err := src.ReadAt(trailer, size-512); err != nil {
		return nil, err
	}
	if string(trailer[:4]) != "koly" {
		return nil, fmt.Errorf("not a UDIF image")
	}
	dataOff := int64(binary.BigEndian.Uint64(trailer[24:]))
	xmlOff := int64(binary.BigEndian.Uint64(trailer[216:]))
	xmlLen := int64(binary.BigEndian.Uint64(trailer[224:]))
	if xmlLen <= 0 || xmlLen > 64<<20 || xmlOff <= 0 || xmlOff+xmlLen > size {
		return nil, fmt.Errorf("UDIF without a usable plist (%d at %d)", xmlLen, xmlOff)
	}
	plistXML := make([]byte, xmlLen)
	if _, err := src.ReadAt(plistXML, xmlOff); err != nil {
		return nil, err
	}
	blkx, err := udifBlkx(plistXML)
	if err != nil {
		return nil, err
	}
	var parts []*udifReader
	for _, b := range blkx {
		r := &udifReader{src: src, cache: map[int][]byte{}}
		if err := r.addBlkx(b, dataOff); err != nil {
			return nil, err
		}
		if len(r.chunks) == 0 {
			continue
		}
		sort.Slice(r.chunks, func(i, j int) bool { return r.chunks[i].out < r.chunks[j].out })
		last := r.chunks[len(r.chunks)-1]
		r.size = last.out + last.outLen
		parts = append(parts, r)
	}
	if len(parts) == 0 {
		return nil, fmt.Errorf("UDIF with no blocks")
	}
	sort.Slice(parts, func(i, j int) bool { return parts[i].size > parts[j].size })
	return parts, nil
}

// addBlkx reads one BLKX table: 'mish', the first sector, the block count, then 40-byte
// descriptors from 200 on.
func (r *udifReader) addBlkx(b []byte, dataOff int64) error {
	if len(b) < 200 || string(b[:4]) != "mish" {
		return fmt.Errorf("BLKX: bad header")
	}
	// The 4-byte field at 36 is not the descriptor count (iOS 16's tables say 3 where
	// the table holds thousands): take the count from the table's own length and stop at
	// the terminator.
	n := (len(b) - udifBLKXHeader) / 40
	first := int64(binary.BigEndian.Uint64(b[8:]))
	sectors := int64(binary.BigEndian.Uint64(b[16:]))
	data := int64(binary.BigEndian.Uint64(b[24:]))
	buffers := binary.BigEndian.Uint32(b[32:])
	r.note = fmt.Sprintf("mish v%d first %d sectors %d data %d buffers %d blocks %d of %d bytes (header said %d)",
		binary.BigEndian.Uint32(b[4:]), first, sectors, data, buffers, n, len(b),
		binary.BigEndian.Uint32(b[36:]))
	for i := 0; i < n; i++ {
		off := udifBLKXHeader + i*40
		if off+40 > len(b) {
			break
		}
		typ := binary.BigEndian.Uint32(b[off:])
		if typ == udifLast {
			break
		}
		sector := int64(binary.BigEndian.Uint64(b[off+8:]))
		count := int64(binary.BigEndian.Uint64(b[off+16:]))
		coff := int64(binary.BigEndian.Uint64(b[off+24:]))
		clen := int64(binary.BigEndian.Uint64(b[off+32:]))
		if typ == udifSkip {
			continue
		}
		if sector < 0 || count < 0 || coff < 0 || clen < 0 || count > 1<<24 || clen > 1<<40 {
			return fmt.Errorf("BLKX block %d: type %#x sector %d count %d at %d+%d", i, typ, sector, count, coff, clen)
		}
		r.chunks = append(r.chunks, udifChunk{typ: typ, out: sector * 512, outLen: count * 512,
			in: dataOff + coff, inLen: clen})
	}
	return nil
}

func (r *udifReader) Size() int64 { return r.size }

// describe says what the image holds, for an error that has to explain a failed open.
func (r *udifReader) describe() string {
	var b strings.Builder
	fmt.Fprintf(&b, "UDIF %d bytes in %d blocks (%s):", r.size, len(r.chunks), r.note)
	for i := 0; i < len(r.chunks) && i < 10; i++ {
		c := r.chunks[i]
		fmt.Fprintf(&b, " [%d: type %#x out %d+%d in %d+%d]", i, c.typ, c.out, c.outLen, c.in, c.inLen)
	}
	return b.String()
}

func (r *udifReader) ReadAt(p []byte, off int64) (int, error) {
	if off < 0 {
		return 0, fmt.Errorf("read at %d", off)
	}
	if off >= r.size {
		return 0, io.EOF
	}
	want := int64(len(p))
	if off+want > r.size {
		want = r.size - off
	}
	done := 0
	for int64(done) < want {
		cur := off + int64(done)
		i := sort.Search(len(r.chunks), func(i int) bool { return r.chunks[i].out+r.chunks[i].outLen > cur })
		if i == len(r.chunks) {
			break
		}
		c := r.chunks[i]
		if c.out > cur { // a hole reads as zeros
			n := int(c.out - cur)
			if n > int(want)-done {
				n = int(want) - done
			}
			for j := 0; j < n; j++ {
				p[done+j] = 0
			}
			done += n
			continue
		}
		data, err := r.chunk(i)
		if err != nil {
			return done, err
		}
		from := cur - c.out
		n := len(data) - int(from)
		if n > int(want)-done {
			n = int(want) - done
		}
		copy(p[done:done+n], data[from:from+int64(n)])
		done += n
	}
	if done == 0 {
		return 0, io.EOF
	}
	return done, nil
}

// chunk decodes one block, keeping the last few (the extract reads a file at a time, so a
// block is often asked for more than once in a row).
func (r *udifReader) chunk(i int) ([]byte, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if b, ok := r.cache[i]; ok {
		return b, nil
	}
	c := r.chunks[i]
	out := make([]byte, c.outLen)
	switch c.typ {
	case udifZero:
	case udifRaw:
		if _, err := r.src.ReadAt(out, c.in); err != nil {
			return nil, err
		}
	case udifZlib:
		zr, err := zlib.NewReader(io.NewSectionReader(r.src, c.in, c.inLen))
		if err != nil {
			return nil, err
		}
		_, err = io.ReadFull(zr, out)
		zr.Close()
		if err != nil {
			return nil, err
		}
	case udifBzip2:
		if _, err := io.ReadFull(bzip2.NewReader(io.NewSectionReader(r.src, c.in, c.inLen)), out); err != nil {
			return nil, err
		}
	case udifLZFSE:
		buf := make([]byte, c.inLen)
		if _, err := r.src.ReadAt(buf, c.in); err != nil {
			return nil, err
		}
		dec := lzfse.DecodeBuffer(buf)
		if int64(len(dec)) < c.outLen {
			return nil, fmt.Errorf("UDIF LZFSE block %d: %d bytes for %d", i, len(dec), c.outLen)
		}
		copy(out, dec)
	default:
		return nil, fmt.Errorf("UDIF block %d: type %#x is not supported", i, c.typ)
	}
	if len(r.cache) >= 4 {
		r.cache = map[int][]byte{}
	}
	r.cache[i] = out
	return out, nil
}

// udifBlkx pulls the base64 BLKX tables out of the UDIF plist. The plist's keys are <key>
// elements rather than element names, so this walks the tokens: a <key>blkx</key> opens the
// array, and an entry's <key>Data</key> gives the table in the <data> that follows.
func udifBlkx(plistXML []byte) ([][]byte, error) {
	dec := xml.NewDecoder(bytes.NewReader(plistXML))
	var out [][]byte
	inArray, expectData, haveData := false, false, false
	var data []byte
	for {
		tok, err := dec.Token()
		if err == io.EOF {
			break
		}
		if err != nil {
			return nil, fmt.Errorf("UDIF plist: %w", err)
		}
		switch t := tok.(type) {
		case xml.StartElement:
			switch t.Name.Local {
			case "key":
				var k string
				if err := dec.DecodeElement(&k, &t); err != nil {
					return nil, fmt.Errorf("UDIF plist: %w", err)
				}
				if inArray {
					expectData = k == "Data"
				} else if k == "blkx" {
					inArray = true
				}
			case "data":
				if expectData {
					var text string
					if err := dec.DecodeElement(&text, &t); err != nil {
						return nil, fmt.Errorf("UDIF plist: %w", err)
					}
					b, err := base64.StdEncoding.DecodeString(strings.Join(strings.Fields(text), ""))
					if err != nil {
						return nil, fmt.Errorf("UDIF plist: %w", err)
					}
					data, haveData, expectData = b, true, false
				}
			}
		case xml.EndElement:
			if t.Name.Local == "dict" && inArray && haveData {
				out = append(out, data)
				data, haveData = nil, false
			}
			if t.Name.Local == "array" && inArray {
				inArray = false
			}
		}
	}
	if len(out) == 0 {
		return nil, fmt.Errorf("UDIF plist without BLKX tables")
	}
	return out, nil
}
