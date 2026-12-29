import unittest

from gpextern import prepare


class GPExternTest(unittest.TestCase):
    declarations = "\t.extern\tpacket, 4\n.extern other,4\n"

    def test_named_accesses(self):
        source = self.declarations + "\tlw\t$2,packet\nsb $3, packet+2 # flag\nlw $4,other\n"
        result = prepare(source, ["packet"], 8)
        self.assertEqual(result, self.declarations + "\tlw\t$2,%gp_rel(packet)($gp)\n"
                         "sb $3, %gp_rel(packet+2)($gp) # flag\nlw $4,other\n")

    def test_unaligned_word_pairs(self):
        for op in ("lw", "sw"):
            source = self.declarations + f"{op}l $2,packet+3\n{op}r $2,packet\n"
            result = prepare(source, ["packet"], 4)
            self.assertEqual(result, self.declarations +
                             f"{op}l $2,%gp_rel(packet+3)($gp)\n"
                             f"{op}r $2,%gp_rel(packet)($gp)\n")

    def test_no_guessing(self):
        for limit, symbol in ((0, "packet"), (2, "packet"), (8, "missing")):
            with self.assertRaises(ValueError):
                prepare(self.declarations + "lw $2,packet\n", [symbol], limit)
        for insn in ("lwl $2,packet+3($4)", "swr $2,packet($3)", "la $2,packet", "lw $2,packet($4)", "lw $2,packetEnd",
                     "lw $2,%lo(packet)($4)", "lw $2,packet; nop"):
            with self.assertRaises(ValueError):
                prepare(self.declarations + insn, ["packet"], 4)
