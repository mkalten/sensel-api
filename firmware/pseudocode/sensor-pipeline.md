# Sensor pipeline — pseudocode

Curated pseudo-C of the pressure-sensing path: scan clock → ADC
acquisition → matrix → per-channel position filter → watershed contact
pipeline → records → frame serializers. Source evidence:
[`../sensor-pipeline.md`](../analysis/sensor-pipeline.md)
[`../architecture.md`](../analysis/architecture.md) §4. Application image
(`0x0802b000` base); RAM addresses as noted.

## Timing

```c
#define TIM2_BASE   0x40000000u    // scan pacer, IRQ28 → 0x0802d3c9 [confirmed]
#define SCAN_TICK   0x20001350u    // accumulator += 0x20001354 per IRQ
#define SCAN_GATE   0x2000134d     // u8 gate byte
#define FRAME_DEADLINE 0x20001374 // TIM2.CNT-derived (0x080398fc→0x0802d398)

// init 0x0802d336 → 0x08039904(TIM2, IRQ28, PSC=72,
//   ARR=1e6/u16[0x20001378]=8000 default, flag=1)  [confirmed]
// PSC=72/ARR=8000 on ~72 MHz → ~123 Hz scan update, CNT ≈1 MHz [confirmed]
// reported frame rate (reg 0x20 SCAN_FRAME_RATE) factory default = 125
//   (0xe0 defaults block writes 0x7d; observed 2000 is mode/calibration-
//   derived) — decoupled from scan clock via deadline [confirmed]
```

## Acquisition

```c
void scan_pass(void) {                          // main loop 0x0802ce00 →
                                                 // 0x0802d270 gated on
                                                 // SCAN_GATE + mutex
                                                 // 0x20001210 [confirmed]
    if (!SCAN_GATE) return;
    SCAN_GATE = 0;
    scan_orchestrator();                        // 0x0802cb90
    rolling_counter_0x20001371++;
}

void scan_orchestrator(void) {                  // 0x0802cb90 [confirmed]
    // 4× oversample per column; u32 accumulate 0x200015d4, /4 →
    // u16 matrix *0x200038b8 (column-major, row stride 95)
    for (col = 0; col < 16; col++) {            // GPIOE pins 0–15
        scan_worker(col);                       // 0x0802c980
    }
    // optional dual-group via state byte 0x20001788
}

void scan_worker(uint8_t col) {                 // 0x0802c980 [confirmed]
    // column pin via GPIO BSRR — record table 0x08057588,
    //   12-byte {port u32, mask u32, set u16, idx u16}; GPIOB tbl 0x08057668
    // ADC mux via GPIOD.ODR[12:8] — mux-code table 0x08057654 (≤32 rows)
    adc12_start(); adc34_start();               // ADSTART both pairs
    poll_eos_and_clear_isr();                   // W1C
    // dual-simultaneous reads, NO DMA (CPU-polled; DMA2 unused) [confirmed]:
    //   ADC12_CDR 0x5000030c: lo=ADC1, hi=ADC2
    //   ADC34_CDR 0x5000070c: lo=ADC3, hi=ADC4
    for (ch = 0; ch < DIM; ch++) {
        delta = max(0, adc_val - u16_baseline[ch]);   // 4 baseline pages
        out[col*DIM + ch] = delta;                    // @ arg2 0x20001714
    }
}
```

## Matrix geometry

```c
struct scan_cfg {                              // 12 B @ 0x08057528+mode*12
    uint8_t dim, dim2;                         // byte0=DIM rows-ish,
                                               // byte1=DIM2 [confirmed]
    // byte6 = 3*DIM+DIM2, byte7 = cols; +8/+10 u16 timing [confirmed]
};
// ptr cell 0x2000178c; sole writer 0x0802c0f4(mode_idx) [confirmed]
// mode = host reg 0x23 SCAN_DETAIL_CONTROL; per-overlay default =
//   descriptor +0x19 [confirmed]
//
// {16,5}→53×93 full-res (SCAN_DETAIL=0: QWERTY/DVORAK/Trackpad)
// {8,3}→27×47 default (SCAN_DETAIL=1)
// {4,2}→14×24 (SCAN_DETAIL=2: MIDI_DRUMS)
// live host changes re-arm via main loop 0x0802ce1a [confirmed]
```

## Per-channel filter & position stage

```c
// 16-channel arena 0x2000d978–0x2000efb8 [confirmed]:
//   0x2000d978  filter configs   16 × 296 B (0x128)
//   0x2000ebf8  drift accum      16 × 12 B  {acc_x, acc_y, f32 weight}
//   0x2000ecb8  EMA state        16 × 20 B  {f32 pair, u32 last-tick}
//   0x2000edf8  solver records   16 × 28 B  {6×f32, u32 tick @+24}
//   0x2000efb8  aux table (0x4c&9 path)

void filter_bank_rebuild(void) {               // 0x08047450 [confirmed]
    // post-store hook for regs 0x34–0x37; reads regfile +0x2b/+0x2c
    // (FILTER_XY_BETA/FCMIN), ÷10000/÷10 → f32, rebuilds all 16
    // channel configs; registers scalars as 0xe2 blobs 0x40–0x42
    // via registrar 0x0804c660. Also called from re-init 0x0803705c.
    // NOTE: the +0 type-B sub-filter it builds has NO consumer —
    // proven absent [confirmed]
}

void position_dispatch(uint8_t ch) {           // 0x08046a60 [confirmed]
    // called per-contact-record build from 0x080353b0
    uint8_t mode = regfile[0x3f];              // = reg 0x4c bitfield
    // re-arms {64.0f, 0.5f} deadzone/gain @ 0x2000d970/74 each call;
    // shifts position history [+0x26]/[+0x28]→[+2]/[+4]
    if (mode & 17)      solver_dual_anchor(ch);   // 0x080466c0
    else if (mode & 5)  ema_dt_scaled(ch);        // 0x08046518 (default)
    else if (mode & 0x40) motion_estimator(ch);   // 0x08046018
    if (mode & 9)       deadzone_gain_filter(ch); // 0x08046408
    // also branches on mode index == 6 (0x20001478 active overlay) [confirmed]
}

void ema_dt_scaled(uint8_t ch) {               // 0x08046518 [confirmed]
    // LIVE consumer of regs 0x34/0x35 — alpha-beta (g-h) filter:
    //   coef_pos  = FILTER_XY_BETA(0x34)  × 0.002  → 0x20001474
    //   coef_rate = FILTER_XY_FCMIN(0x35) × 0.0002 → 0x20001470
    // dt = |tick − state+0x10|; per axis:
    //   α_pos  = min(dt·coef_pos /10000, 1.0)
    //   α_rate = min(dt·coef_rate/10000, 1.0)   (f64 math, sat α=1)
    //   pos'  = (pos+rate)·(1−α_pos)  + α_pos·meas
    //   rate' = rate·(1−α_rate)      + α_rate·(pos'−pos)
    // writes filtered u16 positions to channel record +2/+4
}

void solver_dual_anchor(uint8_t ch) {          // 0x080466c0 [confirmed]
    // ~870 B, d8–d14. Per-channel self-maintaining state:
    //   0x2000edf8+ch*28: anchorA +0/+4, anchorB +8/+12,
    //                    offset accum +16/+20, last-tick +24
    //   0x2000ebf8+ch*12: drift compensator {acc_x, acc_y, weight}
    // confidence/drift (dt-gated >1e-4 s): force-field delta
    //   magnitude → f64 sqrt → /dt → normalized by blob scalars
    //   0x20000390/94/98 (tags 0x40–0x42) → weight EMA;
    //   above threshold, position deltas accumulate into drift
    //   compensator (corrected pos = raw + acc)
    // anchor iteration: both anchors pulled toward corrected pos via
    //   soft deadzones max(0,(d−64)/d) and max(0,(d−256)/d);
    //   anchor separation vs 192.0 scales perpendicular residual →
    //   +16/+20; vcvt.u32 → u16 position → record +2/+4
}

void deadzone_gain_filter(uint8_t ch) {        // 0x08046408 [confirmed]
    // deadzone + smooth-gain + jump-rejection; threshold 64.0
}
void motion_estimator(uint8_t ch) {            // 0x08046018 [confirmed]
    // motion estimation variant (details in sensor-pipeline.md)
}
// timebase: all dt from 0x20001374; |a−b| helper 0x0802d570,
//   f64 compares 0x0802ba40/0x0802ba2c [confirmed]
```

## Contact detection & records

```c
void frame_pipeline(void) {                    // 0x08037450 [confirmed]
    // loads dims from cfg 0x2000178c, thresholds from regfile
    // (u16 lanes +0x36/0x38/0x3a/0x3c/0x43/0x45; bytes +0x33/0x34/0x42),
    // then watershed-labels the matrix:
    //   256-B pixel→label LUT 0x2000b140
    //   per-label 77-B stat records 0x2000b164 (count/sums/min/max/peak)
    //   3×3 regional-peak grid *(0x200038d0)
    // analyzer contact_scan_analyze 0x08032588: 32 level-steps,
    //   8-neighbor table
    //   0x20000124, sign-bit 0x80000000 watershed tags [confirmed]
}

void post_scan_pass(void) {                    // 0x08036a28 [confirmed]
    // per labeled region: stats 0x0802c3e8, area gate ≤0x1400,
    // serial max over 10 peak/force fields (rec +0x48..+0x78) vs
    // threshold 0x20000160 (seeded 0x20000120);
    // accept/update 0x08036ba0; similarity match 0x0803832c
    // (64-bit squared-distance); association 0x08034f4c
}

struct contact_record {                        // 47 B, stride 0x2F [confirmed]
    uint8_t  id;                               // +0 slot ID
    uint8_t  state;                            // +1 (3 = dead)
    uint16_t x_out, y_out;                     // +2/+4 filtered pos
    uint16_t force;                            // +6
    uint16_t shape[3];                         // +8/+0xa ellipse axes
                                             // or bbox w/h [inferred]
    uint16_t area;                             // +0xc (gate ≤0x1400)
    uint16_t extent;                           // +0xe proxy
    // optional block +0xa..+0x25, mask-gated on the wire:
    uint8_t  ellipse[6];                       // +0xa..+0xf {orient,
                                             // major, minor} u16×3
    uint16_t deltas[4];                        // +0x10..+0x17
                                             // {dx,dy,df,darea}
    uint16_t bbox[4];                          // +0x18..+0x1f
                                             // {min_x,min_y,max_x,max_y}
    uint16_t peak[3];                          // +0x20..+0x25
                                             // {peak_x,peak_y,peak_f}
    uint16_t x_track, y_track;                 // +0x26/+0x28 assoc pos
    uint16_t timestamp;                        // +0x2a (not compacted)
    uint8_t  label_idx;                        // +0x2e → 77-B stat rec
    // pools: 0x200035C8 tracked / 0x200085D8 per-frame;
    // ptr array *(0x2000bb90 + idx*4) [confirmed]
};

// reg 0x4b CONTACTS_MASK (file +0x3e, default 1) [confirmed]:
//   bit0 → ellipse finalize call 0x08033c58 vs zero +0xa..+0xf
//   bit2 → and mask,4 @0x080347b6 gates bbox block 0x08034842
//          (label-rec min/max +0x3d..+0x43 → +0x18..+0x1f)
//   bits1/3 → NO compute gate: deltas written unconditionally by
//          association matcher 0x08034f4c (+0x10..+0x17 @0x08035258),
//          peak6 unconditionally by finalizer (+0x20..+0x25
//          @0x08033f4e); all four bits gate wire emission only
//          (0x0802e574); mask byte also published in frame headers
//          via 0x080382b4
```

## Calibration

```c
void calib_load(void) {                        // 0x080479dc [confirmed]
    memcpy(0x2000f038, 0x08020000, 72);       // "cali"/"cal1" magic gates
    // +0x24/+0x30/+0x34/+0x38 floats → params 5–8;
    // cubic coeffs blob +0x08/+0x0c/+0x10 → 128×u16 LUT in CCM SRAM
    //   0x10003d40–0x10003e3f (DMA-invisible):
    //   entry i = u16(min(8.0*(a·i³+b·i²+c·i), ~131068)) else 0xFFFE
    // calibrator 0x080478e4: input u16 ≤127 → LUT 0x0804793a,
    //   else direct cubic eval; ~20 pipeline call sites;
    //   secondary per-pixel correction table via 0x08047980
    //   (base offset blob +0x44) [confirmed]
}
```

## Frame serializers

```c
void scan_frame_producer(void) {               // 0x0802fe2c [confirmed]
    // wire: byte0 TT (0x03 polled / 0x09 async / 0x0a buffered),
    //   0x26 0x00, le16 size (patched post-build), payload:
    //   content-mask(file+0x22) + rolling ctr 0x20001371 +
    //   le32 deadline 0x20001374 + mask-gated sections:
    emit_contacts();                           // 0x0802e574, &4
    emit_accel();                              // 6B 0x0803a5d4, &8
    emit_pressure_rle();                       // 0x08031ba4, &1
    emit_labels_rle();                         // 0x08031fa4, &2
    append_checksum();                         // 0x080312ac
    // async path (file+0x23==2) gates on drain predicate 0x08031340
}

void emit_pressure_rle(void) {                 // 0x08031ba4 [confirmed]
    // u16 image *0x200038b8, row stride 95; W=cfg[3], R=cfg[2]
    // first varint = base = regfile +0x29; if +0x2a==1 each cell →
    //   calibrator 0x080478e4, clamp 0x7fff
    // codec: alternating zero-run varints and per-cell (v−base)
    //   varints; 0x00 = mode-switch marker (NOT terminator);
    //   7/14-bit varints
}

void emit_labels_rle(void) {                   // 0x08031fa4 [confirmed]
    // bytes *0x20008a98 stride 95; raw label 0..29 → LUT *0x2000ba7c
    //   else 0xff null; null-run varints + labelled runs
    //   varint(run)+label, bit7 = stay-labelled on label change
}

void emit_contacts(void) {                     // 0x0802e574 [confirmed]
    // CONTACTS_MASK byte + count 0x20001398 + per-record:
    //   10 B mandatory + optional blocks:
    //   &1 → +10..15, &2 → +16..23, &4 → +24..31, &8 → +32/+34/+36
    //   (variable-width wire path for ellipse/deltas/bbox/peak)
}
```

## Gaps

- Contact-record `shape[3]` (`+8/+0xa`) dual role — ellipse axes vs
  bbox w/h interpretation is `[inferred]`; optional-block layout and
  mask compute/wire gates are confirmed (see struct + mask notes).
