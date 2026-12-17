import java.io.*;
import java.nio.file.*;
import net.sf.openrocket.models.wind.PinkNoiseWindModel;

/** Sample the OR 23.09 process independently of the flight integrator. */
public final class RailWindLog {
    public static void main(String[] args) throws IOException {
        int n = Integer.parseInt(args[1]);
        double dt = Double.parseDouble(args[2]);
        double scale = Double.parseDouble(args[3]);
        try (DataOutputStream out = new DataOutputStream(new BufferedOutputStream(
                Files.newOutputStream(Path.of(args[0]))))) {
            for (int j=4; j<args.length; ++j) {
                PinkNoiseWindModel wind = new PinkNoiseWindModel(Integer.parseInt(args[j]));
                wind.setAverage(10.);
                wind.setStandardDeviation(scale);
                wind.setDirection(0.);
                for (int i=0; i<n; ++i) out.writeDouble(wind.getWindVelocity(i*dt, 0.).y);
            }
        }
    }
}
