import java.io.*;
import java.nio.file.*;
import java.util.*;
import net.sf.openrocket.aerodynamics.*;
import net.sf.openrocket.logging.WarningSet;
import net.sf.openrocket.rocketcomponent.*;
import net.sf.openrocket.rocketcomponent.position.AxialMethod;
import net.sf.openrocket.utils.BasicApplication;

/** Static component breakdown only, on the angles and Mach numbers already logged.
 * No simulation, motor, stochastic inputs or motion propagation. This helper is
 * restricted to the single nose/tube/fin geometry of the archived matched grid.
 */
public final class RailStaticCoefficients {
    private static double number(Properties p, String k) {
        return Double.parseDouble(p.getProperty(k));
    }

    private static void evaluate(Path file, Path samples, Path dest) throws IOException {
        Properties p = new Properties();
        try (Reader r = Files.newBufferedReader(file)) { p.load(r); }
        if (number(p, "transition_length") != 0 || number(p, "lug_count") != 0 ||
            !"true".equals(p.getProperty("matched")) || !"true".equals(p.getProperty("spatial")))
            throw new IllegalArgumentException("Geometry or input mode outside archive");
        double radius = number(p, "diameter") / 2, tip = number(p, "nose");
        Rocket rocket = new Rocket();
        AxialStage stage = new AxialStage();
        rocket.addChild(stage);
        Transition.Shape shape = Transition.Shape.valueOf(p.getProperty("nose_shape").toUpperCase(Locale.ROOT));
        NoseCone nose = new NoseCone(shape, tip, radius);
        if (shape == Transition.Shape.PARABOLIC) nose.setShapeParameter(1);
        stage.addChild(nose);
        BodyTube tube = new BodyTube(number(p, "length")-tip, radius, .001);
        stage.addChild(tube);
        TrapezoidFinSet fins = new TrapezoidFinSet();
        tube.addChild(fins);
        int count = (int) number(p, "fin_count");
        if (count != 3 && count != 4) throw new IllegalArgumentException("Unexpected fin count");
        fins.setFinCount(count);
        fins.setRootChord(number(p, "fin_root"));
        fins.setTipChord(number(p, "fin_tip"));
        fins.setHeight(number(p, "fin_span"));
        fins.setSweep(number(p, "fin_sweep"));
        fins.setThickness(number(p, "fin_thickness"));
        fins.setCrossSection(FinSet.CrossSection.valueOf(p.getProperty("fin_profile").toUpperCase(Locale.ROOT)));
        fins.setAxialMethod(AxialMethod.TOP);
        fins.setAxialOffset(number(p, "fin_position") - tip);
        rocket.enableEvents();
        rocket.update();
        FlightConfiguration config = rocket.getSelectedConfiguration();
        config.update();
        BarrowmanCalculator aero = new BarrowmanCalculator();
        FlightConditions fc = new FlightConditions(config);
        if (Math.abs(fc.getRefLength() - 2*radius) > 1e-12)
            throw new IllegalArgumentException("Reference diameter");
        double an = nose.getComponentPlanformArea(), at = tube.getComponentPlanformArea();
        double ctr = (an*nose.getComponentPlanformCenter()+at*(tip+tube.getComponentPlanformCenter()))/(an+at);
        double front = tip - nose.getFullVolume()/fc.getRefArea();
        Files.writeString(Paths.get(dest.toString()+".geometry"),
                          (an+at) + "," + ctr + "," + front);
        try (BufferedReader in = Files.newBufferedReader(samples);
             PrintWriter out = new PrintWriter(Files.newBufferedWriter(dest))) {
            out.println("t,cn,cp,cm_tip,nose_cn,nose_x,tube_cn,tube_x,fin_cn,fin_x");
            String line;
            while ((line = in.readLine()) != null) {
                String[] data = line.split(",");
                fc.setMach(Double.parseDouble(data[2]));
                fc.setAOA(Double.parseDouble(data[1]));
                // Uniformly spaced 3- or 4-fin sets have azimuth-independent
                // totals. The consumer verifies CN, CP and Cm at every sample.
                Map<RocketComponent,AerodynamicForces> a = aero.getForceAnalysis(config, fc, new WarningSet());
                AerodynamicForces total = a.get(rocket);
                out.print(data[0] + "," + total.getCN() + "," + total.getCP().x + "," + total.getCm());
                for (RocketComponent c : new RocketComponent[]{nose, tube, fins}) {
                    AerodynamicForces part = a.get(c);
                    out.print("," + part.getCN() + "," + part.getCP().x);
                }
                out.println();
            }
            if (out.checkError()) throw new IOException("Incomplete component table");
        }
    }

    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.US);
        new BasicApplication().initializeApplication();
        for (String row : Files.readAllLines(Paths.get(args[0]))) {
            String[] names = row.split("\t");
            evaluate(Paths.get(names[0]), Paths.get(names[1]), Paths.get(names[2]));
        }
    }
}
