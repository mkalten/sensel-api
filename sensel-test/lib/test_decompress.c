// Offline decompressor regression test. Decodes synthetic frames and compares
// output hashes against golden values captured from a run verified bit-exact
// against the original closed-source libSenselDecompress binary, plus checks
// malformed-input rejection and metadata validation.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sensel.h"
#include "sensel_device.h"
#include "sensel_decompress.h"
#include "testutil/frame_encoder.h"

static unsigned char METADATA[6] = {0, 0, 47, 27, 4, 4};

// Golden hashes verified bit-exact against the original closed binary.
static const struct { unsigned int fp, lp, bread, fhash, lhash; } GOLDEN[] = {
  {16, 12, 28, 0x8c8384f5, 0xacfefaf6},
  {184, 51, 235, 0x09a471f6, 0xc3b29376},
  {160, 54, 214, 0x7c08171b, 0x32039537},
  {255, 75, 330, 0x08127f5f, 0x87f5ad1b},
  {16, 12, 28, 0x627d64f5, 0x627fe6f6},
};

static void gen_image(unsigned short *f, unsigned char *l, int nc, int nr, int seed)
{
  for (int i = 0; i < nc * nr; i++) { f[i] = 0; l[i] = 0xFF; }
  unsigned int rng = (unsigned int)seed * 2654435761u + 12345u;
  int nblobs = 1 + seed % 4;
  for (int b = 0; b < nblobs; b++)
  {
    rng = rng * 1103515245u + 12345u;
    int cx = 2 + (rng >> 8) % (nc - 4);
    rng = rng * 1103515245u + 12345u;
    int cy = 2 + (rng >> 8) % (nr - 4);
    rng = rng * 1103515245u + 12345u;
    int radius = 1 + (rng >> 8) % 4;
    int lab = 1 + b;
    for (int y = cy - radius; y <= cy + radius; y++)
      for (int x = cx - radius; x <= cx + radius; x++)
      {
        if (x < 0 || y < 0 || x >= nc || y >= nr) continue;
        int d2 = (x - cx) * (x - cx) + (y - cy) * (y - cy);
        if (d2 > radius * radius) continue;
        unsigned short v = (unsigned short)((radius * radius - d2) * 300 + 100);
        if (v > f[y * nc + x]) { f[y * nc + x] = v; l[y * nc + x] = (unsigned char)lab; }
      }
  }
}

int main(void)
{
  int failures = 0;
  SenselDevice dev;
  memset(&dev, 0, sizeof(dev));
  dev.sensor_info.num_cols = 185;
  dev.sensor_info.num_rows = 105;
  dev.force_value_scale = 8.0f;

  // --- metadata validation ---
  if (senselInitDecompressionHandle((SENSEL_HANDLE)&dev, METADATA) != SENSEL_OK)
    { printf("FAIL: valid metadata rejected\n"); return 1; }

  int total_out = 185 * 105;
  float *force = malloc(sizeof(float) * total_out);
  unsigned char *labels = malloc(total_out);
  SenselFrameData frame;
  unsigned char payload[4096];

  // --- golden decode regression ---
  for (int seed = 0; seed < 5; seed++)
  {
    unsigned short fcoarse[47 * 27];
    unsigned char lcoarse[47 * 27];
    gen_image(fcoarse, lcoarse, 47, 27, seed);

    int fp = enc_encode_forces(fcoarse, 47 * 27, 0, payload, sizeof(payload));
    int lp = enc_encode_labels(lcoarse, 47 * 27, payload + fp, (int)sizeof(payload) - fp);

    memset(&frame, 0, sizeof(frame));
    frame.force_array = force;
    frame.labels_array = labels;
    memset(force, 0, sizeof(float) * total_out);
    memset(labels, 0, total_out);

    unsigned int bread = 0;
    SenselStatus st = senselDecompressFrame((SENSEL_HANDLE)&dev, payload, fp + lp,
                                            FRAME_CONTENT_PRESSURE_MASK | FRAME_CONTENT_LABELS_MASK,
                                            &frame, &bread);
    unsigned int fh = 5381, lh = 5381;
    for (int i = 0; i < total_out; i++)
    {
      unsigned int bits;
      memcpy(&bits, &force[i], 4);
      fh = fh * 33 + bits;
      lh = lh * 33 + labels[i];
    }
    if (st != SENSEL_OK || fh != GOLDEN[seed].fhash || lh != GOLDEN[seed].lhash)
    {
      printf("FAIL: seed %d st=%d fhash=%08x (want %08x) lhash=%08x (want %08x)\n",
             seed, st, fh, GOLDEN[seed].fhash, lh, GOLDEN[seed].lhash);
      failures++;
    }
  }
  printf("golden decode regression: %s\n", failures ? "FAIL" : "PASS");

  // --- malformed inputs: must reject, not crash ---
  unsigned char garbage[64];
  memset(garbage, 0xAA, sizeof(garbage));
  unsigned int bread = 0;
  int mfail = 0;
  for (int len = 0; len < 8; len++)
    if (senselDecompressFrame((SENSEL_HANDLE)&dev, garbage, len,
                              FRAME_CONTENT_PRESSURE_MASK | FRAME_CONTENT_LABELS_MASK,
                              &frame, &bread) == SENSEL_OK)
      mfail++;
  printf("malformed input rejection: %s\n", mfail ? "FAIL" : "PASS");
  failures += mfail;

  // --- boundary corpus: truncated valid frames at every length ---
  // A truncated frame must never decode as SENSEL_OK (it would silently
  // produce corrupt pressure images) and must never crash.
  {
    unsigned short fcoarse[47 * 27];
    unsigned char lcoarse[47 * 27];
    gen_image(fcoarse, lcoarse, 47, 27, 2);

    unsigned char valid[4096];
    int fp = enc_encode_forces(fcoarse, 47 * 27, 0, valid, sizeof(valid));
    int lp = enc_encode_labels(lcoarse, 47 * 27, valid + fp, (int)sizeof(valid) - fp);
    int full = fp + lp;
    int tfail = 0, accepted = 0;

    for (int len = 0; len < full; len++)
    {
      unsigned int br = 0;
      if (senselDecompressFrame((SENSEL_HANDLE)&dev, valid, len,
                                FRAME_CONTENT_PRESSURE_MASK | FRAME_CONTENT_LABELS_MASK,
                                &frame, &br) == SENSEL_OK)
        accepted++;
    }
    // The full-length frame itself must still decode (sanity).
    unsigned int br = 0;
    if (senselDecompressFrame((SENSEL_HANDLE)&dev, valid, full,
                              FRAME_CONTENT_PRESSURE_MASK | FRAME_CONTENT_LABELS_MASK,
                              &frame, &br) != SENSEL_OK)
      { printf("FAIL: full-length frame rejected\n"); tfail++; }

    if (accepted)
      { printf("FAIL: %d truncated frames accepted as valid\n", accepted); tfail++; }
    printf("truncation boundary corpus (%d lengths): %s\n", full, tfail ? "FAIL" : "PASS");
    failures += tfail;

    // --- single-byte corruption: flip each byte of a valid frame ---
    // Must never crash; corruption detection rate is informational.
    int corrupt_accepted = 0, corrupt_rejected = 0;
    for (int pos = 0; pos < full; pos++)
    {
      unsigned char mutated[4096];
      memcpy(mutated, valid, full);
      mutated[pos] ^= 0xFF;
      unsigned int br2 = 0;
      if (senselDecompressFrame((SENSEL_HANDLE)&dev, mutated, full,
                                FRAME_CONTENT_PRESSURE_MASK | FRAME_CONTENT_LABELS_MASK,
                                &frame, &br2) == SENSEL_OK)
        corrupt_accepted++;
      else
        corrupt_rejected++;
    }
    printf("single-byte corruption: %d rejected, %d accepted (of %d)\n",
           corrupt_rejected, corrupt_accepted, full);
  }

  senselFreeDecompressionHandle((SENSEL_HANDLE)&dev);

  // --- invalid metadata rejection ---
  unsigned char bad_meta[6] = {0, 0, 47, 27, 4, 0}; // zero row factor
  memset(&dev, 0, sizeof(dev));
  dev.sensor_info.num_cols = 185;
  dev.sensor_info.num_rows = 105;
  if (senselInitDecompressionHandle((SENSEL_HANDLE)&dev, bad_meta) == SENSEL_OK)
    { printf("FAIL: zero interpolation factor accepted\n"); failures++; }
  else printf("invalid metadata rejection: PASS\n");

  free(force);
  free(labels);

  if (failures) { printf("test_decompress: %d FAILURES\n", failures); return 1; }
  printf("test_decompress: PASS\n");
  return 0;
}
