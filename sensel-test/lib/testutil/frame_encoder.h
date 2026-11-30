// Synthetic frame encoder producing valid pressure/label payloads in the
// device's wire format (inverse of the decompressor's decoder). Used to test
// decompression implementations against known inputs.
#ifndef FRAME_ENCODER_H
#define FRAME_ENCODER_H

#include <string.h>

static int enc_write_varint(unsigned char *out, unsigned short v)
{
  if (v < 0x80)
  {
    out[0] = (unsigned char)v;
    return 1;
  }
  out[0] = (unsigned char)(0x80 | (v & 0x7F));
  out[1] = (unsigned char)(v >> 7);
  return 2;
}

// Encode a coarse force image (integer cell values, 0 = no force).
// Returns payload size, or -1 on overflow.
static int enc_encode_forces(const unsigned short *cells, int total,
                             unsigned short base, unsigned char *out, int cap)
{
  int idx = 0;
  int n   = 0;
  int r;

  r = enc_write_varint(out + idx, base);
  idx += r;

  while (n < total)
  {
    // zero run
    unsigned short zrun = 0;
    while (n < total && cells[n] == 0 && zrun < 0x7FFF)
    {
      zrun++;
      n++;
    }
    if (idx + 2 > cap)
      return -1;
    idx += enc_write_varint(out + idx, zrun);

    // non-zero sequence terminated by a 0
    while (n < total && cells[n] != 0)
    {
      if (idx + 2 > cap)
        return -1;
      idx += enc_write_varint(out + idx, cells[n]);
      n++;
    }
    if (n < total)
    {
      if (idx + 1 > cap)
        return -1;
      idx += enc_write_varint(out + idx, 0); // end of non-zero sequence
    }
  }
  return idx;
}

// Encode a coarse label image (0xFF = null label). Runs of the same label
// are emitted as labelled runs; consecutive distinct labels chain with bit7.
static int enc_encode_labels(const unsigned char *cells, int total,
                             unsigned char *out, int cap)
{
  int idx = 0;
  int n   = 0;

  while (n < total)
  {
    unsigned char lab = cells[n];
    unsigned short run = 1;
    n++;
    while (n < total && cells[n] == lab && run < 0x7FFF)
    {
      run++;
      n++;
    }

    if (idx + 3 > cap)
      return -1;
    idx += enc_write_varint(out + idx, run);

    if (lab != 0xFF)
    {
      // does another labelled run follow immediately?
      int more = (n < total && cells[n] != 0xFF);
      out[idx++] = (unsigned char)((lab & 0x7F) | (more ? 0x80 : 0x00));
    }
  }
  return idx;
}

#endif // FRAME_ENCODER_H
