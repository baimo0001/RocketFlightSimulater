import java.io.*;
import java.nio.file.*;
import java.util.*;
import net.sf.openrocket.utils.BasicApplication;
import net.sf.openrocket.rocketcomponent.*;
import net.sf.openrocket.rocketcomponent.position.AxialMethod;
import net.sf.openrocket.motor.*;
import net.sf.openrocket.util.*;
import net.sf.openrocket.document.*;
import net.sf.openrocket.simulation.*;
import net.sf.openrocket.simulation.listeners.*;
import net.sf.openrocket.aerodynamics.*;
import net.sf.openrocket.logging.*;
import net.sf.openrocket.file.openrocket.OpenRocketSaver;
import net.sf.openrocket.masscalc.RigidBody;

/** Runs the locally installed OpenRocket engine for comparison. */
public class OpenRocketReference {
    static Properties p;
    static double n(String key) { return Double.parseDouble(p.getProperty(key)); }
    static double optional(String key,double fallback) { return Double.parseDouble(p.getProperty(key,Double.toString(fallback))); }
    static double[] array(String key) { return Arrays.stream(p.getProperty(key).split(",")).mapToDouble(Double::parseDouble).toArray(); }
    static void mass(RocketComponent c, double m, double x) {
        c.setMassOverridden(true); c.setOverrideMass(m);
        c.setCGOverridden(true); c.setOverrideCGX(x);
    }
    static double[] stateVector(SimulationStatus status) {
        Coordinate r=status.getRocketPosition(),v=status.getRocketVelocity();
        Coordinate a=status.getRocketOrientationQuaternion().rotateZ(),w=status.getRocketRotationVelocity();
        return new double[]{status.getSimulationTime(),r.x,r.y,r.z,v.x,v.y,v.z,a.x,a.y,a.z,w.x,w.y,w.z,
                            status.isLaunchRodCleared()?0:1};
    }
    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.US);
        new BasicApplication().initializeApplication();
        if(args.length==2 && args[0].equals("--batch")) {
            for(String pair:Files.readAllLines(Paths.get(args[1]))) {
                String[] files=pair.split("\\t",2);
                runCase(files);
            }
        } else runCase(args);
    }
    private static void runCase(String[] args) throws Exception {
        p=new Properties();
        try(Reader r=Files.newBufferedReader(Paths.get(args[0]))) { p.load(r); }
        Path output=Paths.get(args[1]); Files.createDirectories(output);
        Rocket rocket=new Rocket();rocket.setName(p.getProperty("name"));
        AxialStage stage=new AxialStage();rocket.addChild(stage);
        Transition.Shape noseShape=Transition.Shape.valueOf(p.getProperty("nose_shape","conical").toUpperCase(Locale.ROOT));
        NoseCone nose=new NoseCone(noseShape,n("nose"),n("diameter")/2);
        if(noseShape==Transition.Shape.PARABOLIC)nose.setShapeParameter(1.0);
        stage.addChild(nose);mass(nose,0,0);
        double transitionLength=optional("transition_length",0),transitionStart=optional("transition_position",n("length")-transitionLength);
        BodyTube tube=new BodyTube((transitionLength>0?transitionStart:n("length"))-n("nose"),n("diameter")/2,.001);
        stage.addChild(tube);mass(tube,n("airframe_mass"),n("airframe_cg")-n("nose"));
        BodyTube aftTube=null;
        if(transitionLength>0) {
            Transition transition=new Transition();transition.setShapeType(Transition.Shape.CONICAL);
            transition.setForeRadius(n("diameter")/2);transition.setAftRadius(n("aft_diameter")/2);transition.setLength(transitionLength);
            stage.addChild(transition);mass(transition,0,0);
            double aftLength=n("length")-transitionStart-transitionLength;
            if(aftLength>1e-10) {
                aftTube=new BodyTube(aftLength,n("aft_diameter")/2,.001);stage.addChild(aftTube);mass(aftTube,0,0);
            }
        }
        if(optional("lug_count",0)>0) {
            LaunchLug lug=new LaunchLug();tube.addChild(lug);mass(lug,0,0);
            lug.setOuterRadius(n("lug_outer")/2);lug.setInnerRadius(n("lug_inner")/2);lug.setLength(n("lug_length"));
            lug.setInstanceCount((int)n("lug_count"));lug.setInstanceSeparation(.1);
            lug.setAxialMethod(AxialMethod.TOP);lug.setAxialOffset(.1);
        }
        final boolean spatial=Boolean.parseBoolean(p.getProperty("spatial","false"));
        if(spatial) {
            Parachute parachute=new Parachute();tube.addChild(parachute);mass(parachute,0,0);
            parachute.setArea(n("recovery_area"));parachute.setCDAutomatic(false);parachute.setCD(n("recovery_cd"));
            DeploymentConfiguration deployment=parachute.getDeploymentConfigurations().getDefault();
            deployment.setDeployEvent(DeploymentConfiguration.DeployEvent.APOGEE);deployment.setDeployDelay(n("recovery_delay"));
        }
        BodyTube finTube=aftTube!=null && n("fin_position")>=transitionStart+transitionLength-1e-10?aftTube:tube;
        TrapezoidFinSet fins=new TrapezoidFinSet();finTube.addChild(fins);
        fins.setFinCount((int)n("fin_count"));fins.setRootChord(n("fin_root"));fins.setTipChord(n("fin_tip"));
        fins.setHeight(n("fin_span"));fins.setSweep(n("fin_sweep"));fins.setThickness(n("fin_thickness"));
        fins.setCrossSection(FinSet.CrossSection.valueOf(p.getProperty("fin_profile").toUpperCase(Locale.ROOT)));
        fins.setAxialMethod(AxialMethod.TOP);fins.setAxialOffset(n("fin_position")-(finTube==tube?n("nose"):transitionStart+transitionLength));mass(fins,0,0);
        tube.setMotorMount(true);tube.setMotorOverhang(n("motor_position")-(transitionLength>0?transitionStart:n("length"))+.05);
        double[] times=array("times"),forces=array("forces"),remaining=array("remaining");
        Coordinate[] cg=new Coordinate[times.length];
        for(int i=0;i<cg.length;i++) cg[i]=new Coordinate(.05,0,0,n("motor_dry")+remaining[i]);
        ThrustCurveMotor motor=new ThrustCurveMotor.Builder()
            .setManufacturer(Manufacturer.getManufacturer(p.getProperty("manufacturer","Nebula validation")))
            .setDesignation(p.getProperty("motor_name","Teaching curve")).setDescription("Synthetic validation data")
            .setMotorType(Motor.Type.SINGLE).setDiameter(.024).setLength(.1)
            .setTimePoints(times).setThrustPoints(forces).setCGPoints(cg)
            .setStandardDelays(new double[]{0}).setDigest("nebula-validation").build();
        FlightConfigurationId id=new FlightConfigurationId();
        rocket.createFlightConfiguration(id);rocket.setSelectedConfiguration(id);
        MotorConfiguration mc=new MotorConfiguration(tube,id);mc.setMotor(motor);
        mc.setIgnitionEvent(IgnitionEvent.LAUNCH);mc.setEjectionDelay(Double.POSITIVE_INFINITY);
        tube.setMotorConfig(mc,id);rocket.getSelectedConfiguration().update();
        rocket.enableEvents();rocket.update();
        Simulation sim=new Simulation(rocket);sim.setFlightConfigurationId(id);sim.setName(p.getProperty("name"));
        SimulationOptions options=sim.getOptions();
        options.setLaunchRodLength(n("rail"));options.setLaunchRodAngle(Math.toRadians(optional("rail_angle_deg",0)));options.setLaunchIntoWind(false);
        options.setLaunchRodDirection(Math.toRadians(optional("rail_direction_deg",90)));
        boolean nativeFixture=Boolean.parseBoolean(p.getProperty("native_fixture","false"));
        options.setWindSpeedAverage(nativeFixture?optional("wind",0):0);options.setWindSpeedDeviation(0);options.setWindTurbulenceIntensity(0);
        options.setWindDirection(0);
        options.setLaunchAltitude(n("altitude"));options.setISAAtmosphere(true);
        options.setGeodeticComputation(GeodeticComputationStrategy.FLAT);options.setTimeStep(.002);
        options.setRandomSeed((int)optional("simulation_seed",12345));
        final net.sf.openrocket.models.wind.PinkNoiseWindModel gust;
        if(p.containsKey("pink_seed")) {
            gust=new net.sf.openrocket.models.wind.PinkNoiseWindModel((int)n("pink_seed"));
            gust.setAverage(n("pink_mean"));
            gust.setDirection(Math.toRadians(n("pink_from_deg")));
            gust.setStandardDeviation(n("pink_sigma"));
        } else gust=null;
        final boolean matched=p.getProperty("matched").equals("true");
        final double[] eastSeries=p.containsKey("east_wind")?array("east_wind"):new double[]{0,0};
        final double wind=optional("wind",0);
        final double[] northSeries=p.containsKey("north_wind")?array("north_wind"):new double[]{wind,wind};
        final double wstep=optional("wind_step",1.);
        if(eastSeries.length!=northSeries.length || eastSeries.length<2 || wstep<=0)throw new IOException("Invalid wind history");
        final double[] initialAxis=new double[3];
        final double[] effectiveRail={Double.NaN};
        final boolean diagnostics=Boolean.parseBoolean(p.getProperty("diagnostics_trace","false"));
        final double railTraceEnd=optional("rail_trace_end_s",0.);
        final TreeMap<Double,double[]> states=new TreeMap<>();
        final List<double[]> deploymentStates=new java.util.ArrayList<>();
        AbstractSimulationListener listener=new AbstractSimulationListener() {
            void capture(SimulationStatus status) {
                if(diagnostics || railTraceEnd>0)states.put(status.getSimulationTime(),stateVector(status));
            }
            public void startSimulation(SimulationStatus status) {
                if(p.getProperty("effective_rail")!=null)status.setEffectiveLaunchRodLength(n("effective_rail"));
                effectiveRail[0]=status.getEffectiveLaunchRodLength();
                Coordinate initial=status.getRocketOrientationQuaternion().rotateZ();
                initialAxis[0]=initial.x; initialAxis[1]=initial.y; initialAxis[2]=initial.z;
                capture(status);
            }
            public void postStep(SimulationStatus status) { capture(status); }
            public boolean recoveryDeviceDeployment(SimulationStatus status,RecoveryDevice device) {
                if(diagnostics || railTraceEnd>0)deploymentStates.add(stateVector(status));
                capture(status);return true;
            }
            public RigidBody postMassCalculation(SimulationStatus status,RigidBody body) {
                if(!spatial || p.getProperty("inertia_airframe")==null) return body;
                double time=status.getSimulationTime();int i=Arrays.binarySearch(times,time);
                if(i<0)i=-i-2;i=Math.max(0,Math.min(i,times.length-2));
                double u=Math.max(0,Math.min(1,(time-times[i])/(times[i+1]-times[i])));
                double fuel=time>=times[times.length-1]?0:remaining[i]+u*(remaining[i+1]-remaining[i]);
                // This hook is called separately for structure and motor.
                double inertia;
                if(Math.abs(body.getMass()-n("airframe_mass"))<1e-6) inertia=n("inertia_airframe");
                else {
                    double xd=n("inertia_motor_x")-body.cm.x,xp=n("inertia_propellant_x")-body.cm.x;
                    inertia=n("motor_dry")*(n("inertia_propellant_intrinsic")+xd*xd)+fuel*(n("inertia_propellant_intrinsic")+xp*xp);
                }
                return new RigidBody(body.cm,body.Ixx,inertia,inertia);
            }
            public double preGravityModel(SimulationStatus status) { return 9.80665; }
            // OR 23.09 forms v_rel = v + wind (a coming-from vector).
            // The application uses ENU air velocity and v_rel = v - w.
            public Coordinate preWindModel(SimulationStatus status) {
                if(gust!=null)return gust.getWindVelocity(status.getSimulationTime(),status.getRocketPosition().z);
                double idx=Math.max(0.,Math.min(status.getSimulationTime()/wstep,eastSeries.length-1.00000001));
                int k=(int)idx;
                double u=idx-k;
                return new Coordinate(eastSeries[k]+u*(eastSeries[k+1]-eastSeries[k]),northSeries[k]+u*(northSeries[k+1]-northSeries[k]),0);
            }
            public AerodynamicForces postAerodynamicCalculation(SimulationStatus status,AerodynamicForces f) {
                if(matched) {
                    f.setCD(n("cd"));f.setCDaxial(n("cd"));
                    if(!spatial) { f.setCN(0);f.setCm(0);f.setCside(0);f.setCyaw(0); }
                    f.setCroll(0);f.setCrollDamp(0);f.setCrollForce(0);
                }
                return f;
            }
        };
        if(nativeFixture)sim.simulate();else sim.simulate(listener);
        FlightData data=sim.getSimulatedData();FlightDataBranch branch=data.getBranch(0);
        // Preserve dense early states and the bracketing steps for later events.
        Set<Double> eventTimes=new HashSet<>();
        if(railTraceEnd>0)for(FlightEvent event:branch.getEvents()) {
            eventTimes.add(states.floorKey(event.getTime()));
            eventTimes.add(states.ceilingKey(event.getTime()));
        }
        if((diagnostics || railTraceEnd>0) && !nativeFixture) {
            String header="time_s,east_m,north_m,altitude_m,velocity_east_m_s,velocity_north_m_s,velocity_m_s,axis_east,axis_north,axis_up,omega_east_rad_s,omega_north_rad_s,omega_up_rad_s,on_rail";
            for(String name:new String[]{"states.csv","deployment-states.csv"}) {
                try(PrintWriter out=new PrintWriter(Files.newBufferedWriter(output.resolve(name)))) {
                    out.println(header);
                    Collection<double[]> rows=name.equals("states.csv")?states.values():deploymentStates;
                    for(double[] row:rows) {
                        if(!diagnostics && row[0]>railTraceEnd && !eventTimes.contains(row[0]) && name.equals("states.csv"))continue;
                        for(int j=0;j<row.length;j++){if(j>0)out.print(',');out.print(row[j]);}out.println();
                    }
                }
            }
            if(diagnostics)try(PrintWriter out=new PrintWriter(Files.newBufferedWriter(output.resolve("normal-force-sweep.csv")))) {
                out.println("mach,alpha_deg,cn,cna,cp_m,cm_nose");
                BarrowmanCalculator calculator=new BarrowmanCalculator();
                for(double mach:new double[]{.03,.1,.2})for(double angle:new double[]{0,1,5,10,20,35,45,60}) {
                    FlightConditions conditions=new FlightConditions(rocket.getSelectedConfiguration());
                    conditions.setMach(mach);conditions.setAOA(Math.toRadians(angle));
                    AerodynamicForces aero=calculator.getAerodynamicForces(rocket.getSelectedConfiguration(),conditions,new WarningSet());
                    out.printf("%.12g,%.12g,%.12g,%.12g,%.12g,%.12g%n",mach,angle,aero.getCN(),aero.getCNa(),aero.getCP().x,aero.getCm());
                }
            }
        }
        FlightConditions fc=new FlightConditions(rocket.getSelectedConfiguration());fc.setMach(0);fc.setAOA(0);
        double cp=new BarrowmanCalculator().getCP(rocket.getSelectedConfiguration(),fc,new WarningSet()).x;
        try(PrintWriter out=new PrintWriter(Files.newBufferedWriter(output.resolve("summary.csv")))) {
            out.println("apogee_m,max_ascent_speed_m_s,initial_mass_kg,initial_cg_m,cp_m,total_impulse_ns,burn_time_s,launch_rod_speed_m_s,flight_time_s,east_m,north_m,distance_m,max_mach,effective_rail_m,initial_inertia_kg_m2,initial_time_s");
            int last=branch.getLength()-1;
            double east=branch.getByIndex(FlightDataType.TYPE_POSITION_X,last),north=branch.getByIndex(FlightDataType.TYPE_POSITION_Y,last);
            out.printf("%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g,%.12g%n",data.getMaxAltitude(),
                branch.getMaximum(FlightDataType.TYPE_VELOCITY_Z),branch.getByIndex(FlightDataType.TYPE_MASS,0),
                branch.getByIndex(FlightDataType.TYPE_CG_LOCATION,0),cp,motor.getTotalImpulseEstimate(),
                motor.getBurnTime(),data.getLaunchRodVelocity(),branch.getByIndex(FlightDataType.TYPE_TIME,last),east,north,Math.hypot(east,north),branch.getMaximum(FlightDataType.TYPE_MACH_NUMBER),effectiveRail[0],branch.getByIndex(FlightDataType.TYPE_LONGITUDINAL_INERTIA,0),branch.getByIndex(FlightDataType.TYPE_TIME,0));
        }
        if(railTraceEnd>0) {
            // Study-only observables. No intervention in the integration.
            FlightDataType[] columns={FlightDataType.TYPE_TIME,FlightDataType.TYPE_AOA,
                FlightDataType.TYPE_MACH_NUMBER,FlightDataType.TYPE_AIR_PRESSURE,
                FlightDataType.TYPE_NORMAL_FORCE_COEFF,FlightDataType.TYPE_AXIAL_DRAG_COEFF,
                FlightDataType.TYPE_PITCH_MOMENT_COEFF,FlightDataType.TYPE_VELOCITY_TOTAL,
                FlightDataType.TYPE_CP_LOCATION,FlightDataType.TYPE_CG_LOCATION,
                FlightDataType.TYPE_AIR_TEMPERATURE,FlightDataType.TYPE_SPEED_OF_SOUND,
                FlightDataType.TYPE_ALTITUDE,FlightDataType.TYPE_POSITION_X,FlightDataType.TYPE_POSITION_Y,
                FlightDataType.TYPE_VELOCITY_Z,FlightDataType.TYPE_PITCH_DAMPING_MOMENT_COEFF};
            try(PrintWriter out=new PrintWriter(Files.newBufferedWriter(output.resolve("rail.csv")))) {
                out.println("time_s,alpha_rad,mach,pressure_pa,cn,cd_axial,cm,speed_m_s,cp_m,cg_m,temperature_k,sound_m_s,z_m,east_m,north_m,vz_m_s,cm_damping");
                for(int i=0;i<branch.getLength();i++) {
                    double time=branch.getByIndex(columns[0],i);
                    if(time>railTraceEnd && !eventTimes.contains(time) && i<branch.getLength()-1)continue;
                    for(int k=0;k<columns.length;k++) {
                        if(k>0)out.print(',');
                        out.print(branch.getByIndex(columns[k],i));
                    }
                    out.println();
                }
            }
            try(PrintWriter out=new PrintWriter(Files.newBufferedWriter(output.resolve("events.csv")))) {
                out.println("event,time_s");
                for(FlightEvent event:branch.getEvents())out.println(event.getType().name()+","+event.getTime());
            }
        }
        if(Boolean.parseBoolean(p.getProperty("summary_only","false"))) {
            Files.writeString(output.resolve("axis.csv"),initialAxis[0]+","+initialAxis[1]+","+initialAxis[2]);
            return;
        }
        FlightDataType[] types={FlightDataType.TYPE_TIME,FlightDataType.TYPE_ALTITUDE,FlightDataType.TYPE_VELOCITY_Z,
            FlightDataType.TYPE_MASS,FlightDataType.TYPE_CG_LOCATION,FlightDataType.TYPE_CP_LOCATION,
            FlightDataType.TYPE_THRUST_FORCE,FlightDataType.TYPE_DRAG_COEFF,FlightDataType.TYPE_GRAVITY,
            FlightDataType.TYPE_REYNOLDS_NUMBER,FlightDataType.TYPE_FRICTION_DRAG_COEFF,
            FlightDataType.TYPE_PRESSURE_DRAG_COEFF,FlightDataType.TYPE_BASE_DRAG_COEFF,
            FlightDataType.TYPE_LONGITUDINAL_INERTIA,FlightDataType.TYPE_AOA,
            FlightDataType.TYPE_POSITION_X,FlightDataType.TYPE_POSITION_Y,FlightDataType.TYPE_MACH_NUMBER,FlightDataType.TYPE_AXIAL_DRAG_COEFF,
            FlightDataType.TYPE_NORMAL_FORCE_COEFF,FlightDataType.TYPE_PITCH_MOMENT_COEFF,FlightDataType.TYPE_PITCH_DAMPING_MOMENT_COEFF};
        try(PrintWriter out=new PrintWriter(Files.newBufferedWriter(output.resolve("trajectory.csv")))) {
            out.println("time_s,altitude_m,velocity_m_s,mass_kg,cg_m,cp_m,thrust_n,cd,gravity_m_s2,reynolds,cd_friction,cd_pressure,cd_base,inertia_kg_m2,alpha_rad,east_m,north_m,mach,cd_axial,cn,cm,pitch_damping_moment_coefficient");
            double lastWritten=Double.NEGATIVE_INFINITY,outputStep=optional("output_step",0);
            for(int i=0;i<branch.getLength();i++) {
                double time=branch.getByIndex(FlightDataType.TYPE_TIME,i);
                if(i>0 && i<branch.getLength()-1 && time-lastWritten<outputStep-1e-10)continue;
                lastWritten=time;
                for(int j=0;j<types.length;j++) { if(j>0)out.print(',');out.print(branch.getByIndex(types[j],i)); }
                out.println();
            }
        }
        try(PrintWriter out=new PrintWriter(Files.newBufferedWriter(output.resolve("events.csv")))) {
            out.println("event,time_s");
            for(FlightEvent e:branch.getEvents()) out.println(e.getType().name()+","+e.getTime());
        }
        OpenRocketDocument doc=OpenRocketDocumentFactory.createDocumentFromRocket(rocket);
        boolean saveFlight=Boolean.parseBoolean(p.getProperty("save_simulation_data","false"));
        if(saveFlight)doc.addSimulation(sim);
        StorageOptions storage=new StorageOptions();storage.setSaveSimulationData(saveFlight);
        try(OutputStream stream=Files.newOutputStream(output.resolve("reference.ork"))) {
            new OpenRocketSaver().save(stream,doc,storage,new WarningSet(),new ErrorSet());
        }
        Files.writeString(output.resolve("warnings.txt"),data.getWarningSet().toString());
        System.out.println("OPENROCKET_OK "+p.getProperty("name")+" altitude="+data.getMaxAltitude());
    }
}
