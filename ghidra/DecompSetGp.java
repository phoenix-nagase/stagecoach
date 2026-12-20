// Sets $gp for the whole program before analysis, so that $gp-relative
// accesses decompile as the globals they reach. Argument: the value, in hex.
import ghidra.app.script.GhidraScript;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.lang.Register;
import ghidra.program.model.lang.RegisterValue;
import java.math.BigInteger;

public class DecompSetGp extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        BigInteger gp = new BigInteger(args[0].replace("0x", ""), 16);
        Register reg = currentProgram.getRegister("gp");
        for (MemoryBlock b : currentProgram.getMemory().getBlocks()) {
            if (!b.getStart().isMemoryAddress() || b.isOverlay()) continue;
            currentProgram.getProgramContext().setRegisterValue(
                b.getStart(), b.getEnd(), new RegisterValue(reg, gp));
        }
        println("initialized gp 0x" + gp.toString(16));
    }
}
