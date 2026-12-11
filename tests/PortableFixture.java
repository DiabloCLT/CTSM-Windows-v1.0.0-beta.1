import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Scanner;

public class PortableFixture {
    private static void log(String line) {
        System.out.println("[00:00:00] [Server thread/INFO]: " + line);
    }

    public static void main(String[] args) throws Exception {
        log("Starting minecraft server version 1.21.1");
        log("Loading Minecraft 1.21.1 with Fabric Loader (fixture)");
        Files.createDirectories(Path.of("world"));
        log("Done (0.01s)! For help, type \"help\"");
        try (Scanner console = new Scanner(System.in, StandardCharsets.UTF_8)) {
            while (console.hasNextLine()) {
                String command = console.nextLine();
                switch (command) {
                    case "list" -> log("There are 0 of a max of 20 players online: ");
                    case "spark tps" -> {
                        log("TPS from last 5s, 10s, 1m, 5m, 15m:");
                        log("20.0, 20.0, 20.0");
                    }
                    case "stop" -> {
                        log("Stopping server");
                        Files.writeString(Path.of("world", "level.dat"), "Saved by the test fixture.");
                        return;
                    }
                    default -> log(command.startsWith("say ") ? command.substring(4) : command);
                }
            }
        }
    }
}
