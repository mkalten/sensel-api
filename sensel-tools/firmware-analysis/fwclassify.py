"""fwclassify.py

Byte classification of the unclassified gaps in a raw Cortex-M Thumb-2
firmware image. The analyzer has already classified some bytes as 'code'
(decoded instruction bytes) and 'data' (the vector table); this module
subdivides each remaining gap into classified runs.

Flash images are little-endian; erased flash is 0xff; the flash base is
e.g. 0x08000000, SRAM at 0x20000000.
"""


def classify_gap(data, gap_start_off, gap_end_off, refs):
    """Subdivide [gap_start_off, gap_end_off) into classified rows.

    refs keys:
      'literal_offsets': file offsets referenced by PC-relative literal loads
      'pointer_offsets': file offsets of aligned words pointing into valid
                         address spaces
      'table_ranges': list of (start_off, end_off) recovered jump tables
      'image_base', 'image_size': flash mapping

    Returns rows {'start_offset','end_offset','class','confidence'} tiling
    the input extent exactly, no overlaps or holes.
    """
    length = gap_end_off - gap_start_off
    # status stores (class, confidence) for each byte in the gap
    status = [None] * length

    def set_status(start, end, cls, conf):
        s = max(start, gap_start_off)
        e = min(end, gap_end_off)
        for i in range(s - gap_start_off, e - gap_start_off):
            if status[i] is None:
                status[i] = (cls, conf)

    # 1. table_ranges
    for s, e in refs.get('table_ranges', []):
        set_status(s, e, 'table', 'strong')

    # 2. literal_offsets (4-byte aligned)
    for off in refs.get('literal_offsets', set()):
        if gap_start_off <= off < gap_end_off and off % 4 == 0:
            set_status(off, off + 4, 'literal', 'strong')

    # 3. pointer_offsets (4-byte aligned)
    for off in refs.get('pointer_offsets', set()):
        if gap_start_off <= off < gap_end_off and off % 4 == 0:
            set_status(off, off + 4, 'pointer_data', 'inferred')

    # 4. strings (printable ASCII >= 4, optional trailing 0x00)
    i = 0
    while i < length:
        if status[i] is None:
            start = i
            while i < length and 0x20 <= data[gap_start_off + i] <= 0x7e:
                i += 1
            if i < length and data[gap_start_off + i] == 0x00:
                i += 1
            if i - start >= 4:
                set_status(gap_start_off + start, gap_start_off + i, 'string', 'inferred')
        i += 1

    # 5. empty/zero runs
    i = 0
    while i < length:
        if status[i] is None:
            start = i
            val = data[gap_start_off + i]
            if val == 0xff or val == 0x00:
                while i < length and data[gap_start_off + i] == val:
                    i += 1
                run_len = i - start
                if (val == 0xff and run_len >= 4) or (val == 0x00 and run_len >= 16):
                    set_status(gap_start_off + start, gap_start_off + i, 'empty', 'inferred')
        i += 1

    # 6. padding (short 0x00 runs 2-15 at even offset after classified run)
    i = 0
    while i < length:
        if status[i] is None and data[gap_start_off + i] == 0x00:
            start = i
            while i < length and data[gap_start_off + i] == 0x00:
                i += 1
            run_len = i - start
            if 2 <= run_len <= 15 and (gap_start_off + start) % 2 == 0:
                if start > 0 and status[start - 1] is not None:
                    set_status(gap_start_off + start, gap_start_off + i, 'padding', 'inferred')
        i += 1

    # 7. fill unresolved
    for i in range(length):
        if status[i] is None:
            status[i] = ('unresolved', 'unknown')

    # Coalesce
    rows = []
    if length > 0:
        curr_cls, curr_conf = status[0]
        start = gap_start_off
        for i in range(1, length):
            if status[i] != (curr_cls, curr_conf):
                rows.append({'start_offset': start, 'end_offset': gap_start_off + i,
                             'class': curr_cls, 'confidence': curr_conf})
                start = gap_start_off + i
                curr_cls, curr_conf = status[i]
        rows.append({'start_offset': start, 'end_offset': gap_end_off,
                     'class': curr_cls, 'confidence': curr_conf})

    return rows


def summarize(rows):
    """Total byte count per class."""
    summary = {}
    for row in rows:
        cls = row['class']
        size = row['end_offset'] - row['start_offset']
        summary[cls] = summary.get(cls, 0) + size
    return summary
