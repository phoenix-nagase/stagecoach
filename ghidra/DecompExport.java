// Writes Ghidra's decompilation of every function to <outdir>/<name>.c.
// Argument: the output directory.
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;
import java.io.File;
import java.nio.file.Files;
import java.nio.file.StandardOpenOption;

public class DecompExport extends GhidraScript {
    @Override
    public void run() throws Exception {
        File out = new File(getScriptArgs()[0]);
        out.mkdirs();
        DecompInterface ifc = new DecompInterface();
        int n = 0, failed = 0;
        try {
            if (!ifc.openProgram(currentProgram)) {
                throw new IllegalStateException(ifc.getLastMessage());
            }
            for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
                monitor.checkCancelled();
                DecompileResults res = ifc.decompileFunction(f, 120, monitor);
                if (res == null || !res.decompileCompleted() || res.getDecompiledFunction() == null) { failed++; continue; }
                String name = f.getName();
                if (name.contains("/") || name.contains("\\")) { failed++; continue; }
                if (new File(out, name + ".c").exists()) {
                    name += "@0x" + Long.toHexString(f.getEntryPoint().getOffset());
                }
                Files.writeString(new File(out, name + ".c").toPath(),
                    res.getDecompiledFunction().getC(), StandardOpenOption.CREATE_NEW);
                n++;
            }
        } finally {
            ifc.dispose();
        }
        println("exported " + n + " functions, " + failed + " failed");
    }
}
