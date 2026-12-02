// Writes Ghidra's decompilation of every function to <outdir>/<name>.c.
// Argument: the output directory.
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;
import java.io.File;
import java.io.PrintWriter;

public class DecompExport extends GhidraScript {
    @Override
    public void run() throws Exception {
        File out = new File(getScriptArgs()[0]);
        out.mkdirs();
        DecompInterface ifc = new DecompInterface();
        ifc.openProgram(currentProgram);
        int n = 0, failed = 0;
        for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
            if (monitor.isCancelled()) break;
            DecompileResults res = ifc.decompileFunction(f, 120, monitor);
            if (res == null || !res.decompileCompleted()) { failed++; continue; }
            try (PrintWriter w = new PrintWriter(new File(out, f.getName() + ".c"))) {
                w.print(res.getDecompiledFunction().getC());
            }
            n++;
        }
        println("exported " + n + " functions, " + failed + " failed");
    }
}
