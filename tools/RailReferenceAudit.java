import java.io.*;
import java.nio.file.*;
import java.util.*;
import net.sf.openrocket.aerodynamics.*;
import net.sf.openrocket.aerodynamics.barrowman.FinSetCalc;
import net.sf.openrocket.logging.WarningSet;
import net.sf.openrocket.masscalc.RigidBody;
import net.sf.openrocket.motor.*;
import net.sf.openrocket.rocketcomponent.*;
import net.sf.openrocket.rocketcomponent.position.AxialMethod;
import net.sf.openrocket.util.Coordinate;
import net.sf.openrocket.utils.BasicApplication;

/** Offline audit for the archived 23.09 comparison fixtures only. No flight stepper. */
public final class RailReferenceAudit {
    private final Properties p = new Properties();
    double n(String key) { return Double.parseDouble(p.getProperty(key)); }
    double[] a(String key) {
        return Arrays.stream(p.getProperty(key).split(",")).mapToDouble(Double::parseDouble).toArray();
    }
    RailReferenceAudit(Path path) throws IOException {
        try (Reader reader=Files.newBufferedReader(path)) { p.load(reader); }
        if (!"true".equals(p.getProperty("spatial")) || n("motor_position")!=.75 ||
                n("inertia_motor_x")!=.75 || n("inertia_propellant_x")!=.75)
            throw new IllegalArgumentException("Unsupported fixture");
    }
    void mass(Path timesFile,Path output) throws IOException {
        double[] times=a("times"), remaining=a("remaining");
        double dry=n("motor_dry"), xi=n("motor_position"), internal=n("inertia_propellant_intrinsic");
        Coordinate[] cg=new Coordinate[times.length];
        for (int j=0;j<cg.length;j++) cg[j]=new Coordinate(.05,0,0,dry+remaining[j]);
        ThrustCurveMotor curve=new ThrustCurveMotor.Builder()
                .setManufacturer(Manufacturer.getManufacturer("Nebula validation"))
                .setDesignation("Archived").setDescription("offline audit")
                .setMotorType(Motor.Type.SINGLE).setDiameter(.024).setLength(.1)
                .setTimePoints(times).setThrustPoints(a("forces")).setCGPoints(cg)
                .setStandardDelays(new double[]{0}).setDigest("nebula-validation").build();
        RigidBody frame = new RigidBody(new Coordinate(n("airframe_cg"),0,0,n("airframe_mass")),
                                        0,n("inertia_airframe"),n("inertia_airframe"));
        try (BufferedReader in = Files.newBufferedReader(timesFile);
             BufferedWriter writer = Files.newBufferedWriter(output)) {
            String line;
            while ((line=in.readLine())!=null) {
                double time=Double.parseDouble(line);
                int i=Arrays.binarySearch(times,time);
                if(i<0)i=-i-2;
                i=Math.max(0,Math.min(i,times.length-2));
                double u=Math.max(0,Math.min(1,(time-times[i])/(times[i+1]-times[i])));
                double fuel=time>=times[times.length-1]?0:remaining[i]+u*(remaining[i+1]-remaining[i]);
                // Reproduce OpenRocketReference.postMassCalculation on its archived
                // fixed-CG cartridges. Motor interpolation is performed by the JAR.
                double xm=xi-.05+curve.getCMx(time);
                double dx=n("inertia_motor_x")-xm, dp=n("inertia_propellant_x")-xm;
                double iy=dry*(internal+dx*dx)+fuel*(internal+dp*dp);
                RigidBody engine = new RigidBody(new Coordinate(xm,0,0,curve.getTotalMass(time)),0,iy,iy);
                RigidBody total=frame.add(engine);
                writer.write(line+","+total.getMass()+","+total.cm.x+","+total.getLongitudinalInertia()+"\n");
            }
        }
    }
    void damping(Path dest) throws IOException {
        if (n("transition_length")!=0 || n("lug_count")!=0)
            throw new IllegalArgumentException("Archived plain geometry only");
        double radius=n("diameter")/2, tip=n("nose"), length=n("length");
        Rocket rocket=new Rocket();
        AxialStage stage=new AxialStage();
        rocket.addChild(stage);
        Transition.Shape shape=Transition.Shape.valueOf(p.getProperty("nose_shape").toUpperCase(Locale.ROOT));
        NoseCone nose=new NoseCone(shape,tip,radius);
        if(shape==Transition.Shape.PARABOLIC)nose.setShapeParameter(1.);
        stage.addChild(nose);
        BodyTube tube=new BodyTube(length-tip,radius,.001);
        stage.addChild(tube);
        TrapezoidFinSet fins=new TrapezoidFinSet();
        tube.addChild(fins);
        fins.setFinCount((int)n("fin_count"));
        fins.setRootChord(n("fin_root"));
        fins.setTipChord(n("fin_tip"));
        fins.setHeight(n("fin_span"));
        fins.setSweep(n("fin_sweep"));
        fins.setThickness(n("fin_thickness"));
        fins.setCrossSection(FinSet.CrossSection.valueOf(p.getProperty("fin_profile").toUpperCase(Locale.ROOT)));
        fins.setAxialMethod(AxialMethod.TOP);
        fins.setAxialOffset(n("fin_position")-tip);
        rocket.enableEvents();
        rocket.update();
        FlightConfiguration config=rocket.getSelectedConfiguration();
        config.update();
        FlightConditions fc=new FlightConditions(config);
        double x=fc.getPitchCenter().x;
        double meanD=(nose.getComponentPlanformArea()+tube.getComponentPlanformArea())/length;
        double mid=fins.toAbsolute(new Coordinate(new FinSetCalc(fins).getMidchordPos()))[0].x;
        double body=.275*meanD*(Math.pow(x,4)+Math.pow(length-x,4));
        double fin=.6*Math.min(fins.getFinCount(),4)*fins.getPlanformArea()*Math.pow(Math.abs(mid-x),3);
        double multiplier=3*(body+fin)/(fc.getRefArea()*fc.getRefLength());
        // Independently check geometry against the public static API, never fit to logs.
        fc.setMach(.1);
        fc.setAOA(.12);
        BarrowmanCalculator calc=new BarrowmanCalculator();
        double cap=calc.getAerodynamicForces(config,fc,new WarningSet()).getCm();
        double maxDiff=0;
        for(double rate:new double[]{-.7,-.1,0.,.1,.7,100.}) {
            fc.setPitchRate(rate);
            double expected=Math.signum(rate)*Math.min(cap,multiplier*Math.pow(rate/fc.getVelocity(),2));
            double got=calc.getAerodynamicForces(config,fc,new WarningSet()).getPitchDampingMoment();
            maxDiff=Math.max(maxDiff,Math.abs(expected-got));
        }
        if(!(maxDiff<1.e-10))throw new IllegalStateException("Static damping check "+maxDiff);
        Files.writeString(dest,multiplier+","+x+","+mid+","+maxDiff+"\n");
    }
    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.US);
        new BasicApplication().initializeApplication();
        for(String line:Files.readAllLines(Path.of(args[0]))) {
            String[] files=line.split("\t");
            RailReferenceAudit audit=new RailReferenceAudit(Path.of(files[0]));
            audit.mass(Path.of(files[1]),Path.of(files[2]));
            if(files.length>3)audit.damping(Path.of(files[3]));
        }
    }
}
