#!/usr/bin/env python3
"""Compare the arm64 clock object with the owner's offline CMUCAL tables."""
from pathlib import Path
from struct import unpack_from
import sys

from elftools.elf.elffile import ELFFile


class Image:
    """Read arm64 RELA pointers as (section, offset), without loading code."""

    def __init__(self, stream, section):
        self.elf = ELFFile(stream)
        assert self.elf['e_machine'] == 'EM_AARCH64'
        assert self.elf['e_type'] == 'ET_REL' and self.elf.little_endian
        self.syms = self.elf.get_section_by_name('.symtab')
        self.idx = self.elf.get_section_index(section)
        self.data = self.elf.get_section(self.idx).data()
        self.strings = {}
        self.refs = {}
        for rel in self.elf.get_section_by_name('.rela' + section).iter_relocations():
            if rel['r_info_type'] == 257:  # R_AARCH64_ABS64
                sym = self.syms.get_symbol(rel['r_info_sym'])
                self.refs[rel['r_offset']] = (sym['st_shndx'], sym['st_value'] + rel['r_addend'])

    def ptr(self, addr):
        section, offset = self.refs[addr]
        assert section == self.idx
        return offset

    def text(self, addr):
        section, offset = self.refs[addr]
        if section not in self.strings:
            self.strings[section] = self.elf.get_section(section).data()
        data = self.strings[section]
        return data[offset:data.index(b'\0', offset)].decode()

    def u32(self, addr):
        return unpack_from('<I', self.data, addr)[0]

    def symbol(self, name):
        sym, = self.syms.get_symbol_by_name(name)
        assert sym['st_shndx'] == self.idx
        return sym['st_value'], sym['st_size']

    def records(self, name, stride, count):
        offset, size = self.symbol(name)
        assert size == stride * count, name
        return range(offset, offset + size, stride)


def stock(ko):
    def table(kind, stride):
        name = 'cmucal_' + kind
        count = ko.u32(ko.symbol(name + '_size')[0])
        return ko.records(name + '_list', stride, count)

    def lookup(addr, records):
        key = ko.u32(addr)
        row = records[key & 0xffff]
        assert ko.u32(row) == key
        return row

    blocks = table('sfr_block', 40)
    regs = table('sfr', 24)
    fields = table('sfr_access', 24)
    clocks = {}
    for name, stride in [('fixed_rate', 64), ('mux', 72), ('div', 56), ('gate', 56)]:
        for p in table(name, stride):
            if ko.u32(p):
                clocks[ko.u32(p)] = (ko.text(p + 16), p)
    indexed = {name: p for name, p in clocks.values()}

    def describe(name):
        p = indexed[name]
        a = lookup(p + 24, fields)
        r = lookup(a + 20, regs)
        b = lookup(r + 20, blocks)
        assert ko.u32(b + 16) == 0x10800000 and ko.u32(b + 20) == 0
        assert ko.u32(r + 16) < ko.u32(b + 32)
        if name.startswith('MUX_'):
            parents = tuple(clocks[ko.u32(ko.ptr(p + 56) + 4*i)][0]
                            for i in range(ko.u32(p + 64)))
        else:
            parents = (clocks[ko.u32(p + 8)][0],)
        return ko.u32(r + 16), ko.data[a + 16], ko.data[a + 17], parents
    return describe


def linux(obj):
    # linux-komodo arm64 struct samsung_cmu_info, with the local ro_gate_clks.
    cmu, size = obj.symbol('peric0_cmu')
    assert size == 200 and obj.u32(cmu + 108) == 34
    result = {}
    for group, index, stride in [('muxes', 16, 56), ('dividers', 32, 56),
                                 ('gates', 48, 48), ('ro_gates', 64, 48)]:
        rows = obj.records('peric0_' + group, stride, obj.u32(cmu + index + 8))
        assert obj.ptr(cmu + index) == rows.start
        for p in rows:
            key = obj.u32(p)
            name = obj.text(p + 8)
            assert key not in result
            if group == 'muxes':
                assert obj.data[p + 50] == 8  # CLK_MUX_READ_ONLY
                parents = tuple(obj.text(obj.ptr(p + 16) + 8*i) for i in range(obj.data[p + 24]))
                off = p + 40
            else:
                if group == 'dividers':
                    assert obj.data[p + 42] == 32  # CLK_DIVIDER_READ_ONLY
                elif key != 2:
                    assert group == 'ro_gates'
                parents = (obj.text(p + 16),)
                off = p + 32
            width = obj.data[off + 9] if stride == 56 else 1
            assert obj.u32(off + 4) == 0
            result[key] = (name, (obj.u32(off), obj.data[off + 8], width, parents))
    assert sorted(result) == list(range(1, 34))
    return result


def compare(ko, obj):
    describe = stock(ko)
    compiled = linux(obj)
    translate = {'OSCCLK_PERIC0': 'oscclk', 'CLKCMU_PERIC0_IP': 'zumapro_dout_peric0_ip',
                 'MUX_CLKCMU_PERIC0_NOC_USER': 'zumapro_peric0_noc_user'}
    for bus, first in [(1, 29), (2, 3), (3, 8), (4, 13), (5, 18), (6, 23)]:
        root = f'PERIC0_USI{bus}_USI'
        gate = f'CLK_BLK_PERIC0_UID_USI{bus}_USI_IPCLKPORT_'
        names = [f'MUX_CLKCMU_{root}_USER', 'DIV_CLK_' + root, gate + 'IPCLK',
                 gate + 'PCLK', f'GOUT_BLK_PERIC0_UID_RSTNSYNC_CLK_{root}_IPCLKPORT_CLK']
        suffixes = ['mout_peric0_usi%d_user', 'dout_peric0_usi%d', 'gout_peric0_usi%d_ipclk',
                    'gout_peric0_usi%d_pclk', 'gout_peric0_usi%d_rstnsync']
        for key, (name, suffix) in enumerate(zip(names, suffixes), first):
            label = 'zumapro_' + (suffix % bus)
            off, shift, width, parents = describe(name)
            expected = (label, (off, shift, width, tuple(translate[k] for k in parents)))
            assert compiled[key] == expected, (key, compiled[key], expected)
            translate[name] = label
    print('PERIC0 USI1..6: 30 compiled clocks agree with stock offsets, fields and parents')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    with open(sys.argv[1], 'rb') as src, (Path(sys.argv[2]) / 'clk-zumapro.o').open('rb') as arm:
        compare(Image(src, '.data'), Image(arm, '.init.rodata'))
