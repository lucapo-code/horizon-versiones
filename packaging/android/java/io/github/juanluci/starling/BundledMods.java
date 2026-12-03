package io.github.juanluci.starling;

import android.content.Context;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

/**
 * The content mod the APK carries (assets/create.hmod: Create), put in the game folder's
 * horizon-mods/ on every start when it is missing or differs, and turned on in horizon-mods.txt
 * the first time (the player's later choice there is kept). The mod fetches Create's textures
 * itself (assets.fetch) when the game starts.
 */
final class BundledMods {
    private static final String ASSET = "create.hmod";
    private static final String ID = "create";

    private BundledMods() {}

    static void install(Context context, String shared) {
        try {
            byte[] wanted = read(context.getAssets().open(ASSET));
            File root = GameFolder.choose(context.getFilesDir(), shared).file(GameFolder.ROOT);
            File mods = new File(root, "horizon-mods");
            mods.mkdirs();
            File target = new File(mods, ASSET);
            if (!target.isFile() || target.length() != wanted.length
                    || !java.util.Arrays.equals(read(new java.io.FileInputStream(target)), wanted)) {
                FileOutputStream out = new FileOutputStream(target);
                try { out.write(wanted); } finally { out.close(); }
            }
            File settings = new File(root, "horizon-mods.txt");
            String text = settings.isFile()
                    ? new String(read(new java.io.FileInputStream(settings)), StandardCharsets.UTF_8) : "";
            if (!text.contains("mod." + ID + ":")) {
                if (!text.isEmpty() && !text.endsWith("\n")) text += "\n";
                text += "mod." + ID + ":true\n";
                FileOutputStream out = new FileOutputStream(settings);
                try { out.write(text.getBytes(StandardCharsets.UTF_8)); } finally { out.close(); }
            }
        } catch (Exception e) {
            android.util.Log.w("starling", "Bundled mod not installed", e);
        }
    }

    private static byte[] read(InputStream in) throws java.io.IOException {
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[65536];
            for (int n; (n = in.read(buffer)) > 0; ) out.write(buffer, 0, n);
            return out.toByteArray();
        } finally {
            in.close();
        }
    }
}
