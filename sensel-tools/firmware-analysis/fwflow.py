"""fwflow.py

Indirect control-flow recovery helpers for a raw little-endian Cortex-M4
Thumb-2 firmware analyzer.

This module reconstructs the edges that a plain linear/recursive disassembler
cannot see on its own:

  * `tbb [pc, rX]` / `tbh [pc, rX, lsl #1]` table branches  -> jump tables
  * `blx rX` indirect calls built from `movw`/`movt`, pc-relative literals,
    register copies, or runtime (RAM) loads.

Design philosophy: this feeds a reverse-engineering database where an
incorrect edge is strictly worse than a missing one.  Every ambiguous case
therefore fails closed (returns None / marks entries invalid) rather than
guessing.

All public functions are pure: they depend only on their arguments plus a few
imported capstone constants, and use nothing else beyond the Python stdlib.

Instruction dict format (as produced by the caller):

    {
        'offset':    int,   # absolute instruction address
        'mnemonic':  str,   # lowercase, e.g. 'tbb', 'movw', 'ldr.w'
        'operands':  [ (type, reg_or_imm, mem_base, mem_index, mem_disp), ... ],
        'text':      str,   # full textual disassembly (mnemonic + op_str)
    }

Operand tuple fields:
    type        : one of CS_OP_REG / CS_OP_IMM / CS_OP_MEM
    reg_or_imm  : register name string (REG) or integer immediate (IMM)
    mem_base    : register name string for a memory base (MEM), e.g. 'pc'
    mem_index   : register name string or None (MEM)
    mem_disp    : integer displacement (MEM)
"""

from capstone import CS_OP_REG, CS_OP_IMM, CS_OP_MEM
from capstone.arm import ARM_REG_PC, ARM_REG_LR  # noqa: F401  (documented imports)


# --------------------------------------------------------------------------
# Small operand accessors
# --------------------------------------------------------------------------

def _ops(insn):
    """Return the operand list of an instruction dict (possibly empty)."""
    return insn.get('operands') or []


def _op_type(op):
    return op[0]


def _is_reg(op):
    return len(op) >= 2 and op[0] == CS_OP_REG


def _is_imm(op):
    return len(op) >= 2 and op[0] == CS_OP_IMM


def _is_mem(op):
    return len(op) >= 5 and op[0] == CS_OP_MEM


def _reg_name(op):
    """Register name (lowercase) for a REG operand, else None."""
    if _is_reg(op) and isinstance(op[1], str):
        return op[1].lower()
    return None


def _imm_val(op):
    if _is_imm(op):
        return int(op[1])
    return None


def _mem_base(op):
    if _is_mem(op) and isinstance(op[2], str):
        return op[2].lower()
    return None


def _mem_disp(op):
    if _is_mem(op):
        try:
            return int(op[4])
        except (TypeError, ValueError):
            return 0
    return 0


def _is_terminator(insn):
    """Crude ret-like / flow terminator detector used to bound backward scans."""
    m = insn.get('mnemonic', '').lower()
    text = insn.get('text', '').lower()
    if m == 'bx':
        return True
    if m.startswith('pop') and 'pc' in text:
        return True
    if m == 'ret':
        return True
    return False


# --------------------------------------------------------------------------
# 1. Table-branch index bound recovery
# --------------------------------------------------------------------------

def find_index_bound(preceding, index_reg_name):
    """Recover the number of entries of a table branch from its guard `cmp`.

    Searches backwards for the nearest `cmp index_reg, #imm`.  Valid indices
    are 0..imm inclusive, so the entry count is imm + 1.

    Returns (count, confidence) with confidence in {'strong', 'inferred'},
    or None when no usable `cmp` is found.  Scanning stops after crossing
    48 bytes of instructions or a ret-like terminator.  Confidence is
    'strong' when the `cmp` is within 12 bytes of the branch, else 'inferred'.
    """
    if not preceding:
        return None

    want = index_reg_name.lower()
    # The branch sits immediately after the last decoded predecessor; use its
    # address as the reference point for distance measurements.
    branch_ref = preceding[-1]['offset']

    for insn in reversed(preceding):
        dist = branch_ref - insn['offset']
        if dist > 48:
            break
        if _is_terminator(insn):
            break

        if insn.get('mnemonic', '').lower() == 'cmp':
            ops = _ops(insn)
            if len(ops) >= 2 and _reg_name(ops[0]) == want and _is_imm(ops[1]):
                imm = _imm_val(ops[1])
                if imm is None or imm < 0:
                    continue
                count = imm + 1
                confidence = 'strong' if dist <= 12 else 'inferred'
                return (count, confidence)

    return None


# --------------------------------------------------------------------------
# 2. Jump-table materialization
# --------------------------------------------------------------------------

def recover_jump_table(image_data, image_base, image_size,
                       insn_addr, insn_size, is_tbh, count):
    """Read and validate a tbb/tbh jump table.

    The architectural PC for tbb/tbh is insn_addr + 4; since both are 4-byte
    instructions, pc_base = insn_addr + insn_size and the table physically
    starts there.  Each entry is a byte (tbb) or little-endian halfword (tbh);
    the branch target is pc_base + 2 * entry.
    """
    pc_base = insn_addr + insn_size
    entry_size = 2 if is_tbh else 1
    table_offset = pc_base - image_base
    table_size = count * entry_size

    img_end = image_base + image_size

    targets = []
    invalid_indices = []

    for i in range(count):
        pos = table_offset + i * entry_size

        # Never probe beyond the image.
        if pos < 0 or pos + entry_size > len(image_data) or pos + entry_size > image_size:
            invalid_indices.append(i)
            continue

        entry = int.from_bytes(image_data[pos:pos + entry_size], 'little')
        target = pc_base + 2 * entry

        if not _valid_target(image_data, image_base, img_end, image_size, target):
            invalid_indices.append(i)
            continue

        targets.append(target)

    valid_count = len(targets)
    confidence = 'strong' if (valid_count == count and count > 0) else 'inferred'

    return {
        'targets': targets,
        'table_offset': table_offset,
        'table_size': table_size,
        'valid_count': valid_count,
        'invalid_indices': invalid_indices,
        'confidence': confidence,
    }


def _valid_target(image_data, image_base, img_end, image_size, target):
    """Crude validity check for a decoded branch target."""
    if target % 2 != 0:
        return False
    if target < image_base or target >= img_end:
        return False

    toff = target - image_base
    if toff < 0 or toff >= len(image_data) or toff >= image_size:
        return False

    end = min(toff + 4, len(image_data), image_size)
    chunk = image_data[toff:end]
    if not chunk:
        return False

    # Reject obvious filler (all 0x00 or all 0xff).
    if all(b == 0x00 for b in chunk):
        return False
    if all(b == 0xff for b in chunk):
        return False

    return True


# --------------------------------------------------------------------------
# 3. Register value chasing (for blx targets)
# --------------------------------------------------------------------------

_WRITER_MNEMONICS = (
    'movw', 'movt', 'mov.w', 'mov', 'ldr.w', 'ldr.n', 'ldr',
)


def _is_writer(insn, reg):
    """True if `insn` writes register `reg` via its first operand."""
    m = insn.get('mnemonic', '').lower()
    if not any(m == w or m.startswith(w) for w in _WRITER_MNEMONICS):
        return False
    ops = _ops(insn)
    if not ops:
        return False
    return _reg_name(ops[0]) == reg


def chase_register_value(preceding, reg_name, normalize_fn, max_depth=6):
    """Chase the backward dataflow of `reg_name` to recover a blx target source.

    Returns a dict::

        {'kind': 'constructed'|'literal'|'runtime_load',
         'value': int|None, 'literal_addr': int|None,
         'base_reg': str|None, 'disp': int|None,
         'confidence': 'strong'|'inferred'}

    or None when the value cannot be recovered.  Fails closed on ambiguity
    (e.g. a lone `movt`, an intervening write between `movw`/`movt`, or an
    unsupported producing instruction).
    """
    if max_depth <= 0 or not preceding:
        return None

    reg = reg_name.lower()

    # All writers of `reg` within the window, in ascending offset order.
    writers = [insn for insn in preceding if _is_writer(insn, reg)]
    if not writers:
        return None

    last = writers[-1]
    m = last.get('mnemonic', '').lower()
    ops = _ops(last)

    # ---- movt (most recent write) : must be paired with an earlier movw ----
    if m.startswith('movt'):
        movt = last
        movt_imm = _first_imm(movt)
        if movt_imm is None:
            return None
        # Nearest movw for the same reg strictly before this movt.
        movw = None
        for insn in writers:
            if insn is movt:
                continue
            if insn['offset'] < movt['offset'] and \
                    insn.get('mnemonic', '').lower().startswith('movw'):
                movw = insn  # keep the latest such movw
        if movw is None:
            return None
        # Fail closed if any other write to reg happens between movw and movt.
        for insn in writers:
            if insn is movw or insn is movt:
                continue
            if movw['offset'] < insn['offset'] < movt['offset']:
                return None
        movw_imm = _first_imm(movw)
        if movw_imm is None:
            return None
        value = ((movt_imm & 0xffff) << 16) | (movw_imm & 0xffff)
        return {
            'kind': 'constructed',
            'value': normalize_fn(value),
            'literal_addr': None,
            'base_reg': None,
            'disp': None,
            'confidence': 'strong',
        }

    # ---- lone movw : incomplete 32-bit constant, fail closed --------------
    if m.startswith('movw'):
        # Tolerate reversed ordering: look for a movt anywhere in the window.
        movw = last
        movt = None
        for insn in writers:
            if insn is movw:
                continue
            if insn.get('mnemonic', '').lower().startswith('movt'):
                movt = insn
        if movt is None:
            return None
        # Guard against intervening writers.
        lo, hi = sorted((movw['offset'], movt['offset']))
        for insn in writers:
            if insn is movw or insn is movt:
                continue
            if lo < insn['offset'] < hi:
                return None
        movw_imm = _first_imm(movw)
        movt_imm = _first_imm(movt)
        if movw_imm is None or movt_imm is None:
            return None
        value = ((movt_imm & 0xffff) << 16) | (movw_imm & 0xffff)
        return {
            'kind': 'constructed',
            'value': normalize_fn(value),
            'literal_addr': None,
            'base_reg': None,
            'disp': None,
            'confidence': 'strong',
        }

    # ---- ldr : pc-relative literal, or runtime load -----------------------
    if m.startswith('ldr'):
        mem_op = None
        for op in ops[1:]:
            if _is_mem(op):
                mem_op = op
                break
        if mem_op is None:
            return None
        base = _mem_base(mem_op)
        disp = _mem_disp(mem_op)
        if base == 'pc':
            literal_addr = ((last['offset'] + 4) & ~2) + disp
            return {
                'kind': 'literal',
                'value': None,
                'literal_addr': literal_addr,
                'base_reg': None,
                'disp': disp,
                'confidence': 'strong',
            }
        if base is not None:
            # Load from a (RAM) base register: runtime callback, not static.
            return {
                'kind': 'runtime_load',
                'value': None,
                'literal_addr': None,
                'base_reg': base,
                'disp': disp,
                'confidence': 'inferred',
            }
        return None

    # ---- mov : register copy (recurse) or immediate (fail closed) ---------
    if m.startswith('mov'):
        if len(ops) >= 2 and _is_reg(ops[1]):
            src = _reg_name(ops[1])
            if src is None or src == reg:
                return None
            # Chase the source register using only instructions before this mov.
            window = [insn for insn in preceding if insn['offset'] < last['offset']]
            return chase_register_value(window, src, normalize_fn, max_depth - 1)
        # mov reg, #imm -> not a trustworthy pointer source; fail closed.
        return None

    return None


def _first_imm(insn):
    """Return the first immediate operand value of an instruction, else None."""
    for op in _ops(insn):
        if _is_imm(op):
            return _imm_val(op)
    return None


# --------------------------------------------------------------------------
# 4. blx classification wrapper
# --------------------------------------------------------------------------

def classify_blx(preceding, reg_name, normalize_fn):
    """Classify a `blx reg_name` indirect call.

    Thin wrapper over chase_register_value: a 'runtime_load' result is
    re-labelled 'runtime_callback' so callers can distinguish statically
    resolvable targets from RAM-registered callbacks.
    """
    result = chase_register_value(preceding, reg_name, normalize_fn)
    if result is not None and result.get('kind') == 'runtime_load':
        result['kind'] = 'runtime_callback'
    return result
