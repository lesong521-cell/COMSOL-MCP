import com.comsol.model.Model;
import com.comsol.model.ModelNode;
import com.comsol.model.NumericalFeature;
import com.comsol.model.physics.MultiphysicsCoupling;
import com.comsol.model.physics.Physics;
import com.comsol.model.util.ModelUtil;

import java.util.Locale;

/** A standalone COMSOL Java API reference for one-way DC Joule heating. */
public class JouleHeating {
    public static void main(String[] args) {
        run();
    }

    public static Model run() {
        Model model = ModelUtil.create("JouleHeating");
        model.param().set("L", "0.1[m]");
        model.param().set("w", "0.02[m]");
        model.param().set("Vapp", "2[V]");
        model.param().set("Tend", "300[K]");
        model.param().set("sigma0", "1000[S/m]");
        model.param().set("k0", "10[W/(m*K)]");

        ModelNode component = model.component().create("comp1", true);
        component.geom().create("geom1", 3);
        component.geom("geom1").create("bar", "Block");
        component.geom("geom1").feature("bar").set("size", new String[]{"L", "w", "w"});
        component.geom("geom1").run();
        selectEnd(component, "left", "0[m]");
        selectEnd(component, "right", "L");

        component.material().create("mat1", "Common");
        component.material("mat1").propertyGroup("def").set("electricconductivity", "sigma0");
        component.material("mat1").propertyGroup("def").set("relativepermittivity", "1");
        component.material("mat1").propertyGroup("def").set("thermalconductivity", "k0");
        component.material("mat1").propertyGroup("def").set("density", "1000[kg/m^3]");
        component.material("mat1").propertyGroup("def").set("heatcapacity", "1000[J/(kg*K)]");

        // Leave the four side faces electrically and thermally insulating.
        Physics ec = component.physics().create("ec", "ConductiveMedia", "geom1");
        ec.create("gnd1", "Ground", 2);
        ec.feature("gnd1").selection().named("left");
        ec.create("pot1", "ElectricPotential", 2);
        ec.feature("pot1").selection().named("right");
        ec.feature("pot1").set("V0", "Vapp");

        Physics ht = component.physics().create("ht", "HeatTransfer", "geom1");
        for (String end : new String[]{"left", "right"}) {
            ht.create("temp_" + end, "TemperatureBoundary", 2);
            ht.feature("temp_" + end).selection().named(end);
            ht.feature("temp_" + end).set("T0", "Tend");
        }

        MultiphysicsCoupling heating = component.multiphysics()
            .create("emh1", "ElectromagneticHeating", "geom1");
        heating.set("EMHeat_physics", "ec");
        heating.set("Heat_physics", "ht");
        heating.selection().all();

        component.mesh().create("mesh1");
        component.mesh("mesh1").autoMeshSize(4);
        component.mesh("mesh1").run();
        model.study().create("std1");
        model.study("std1").create("stat", "Stationary");
        model.study("std1").run();
        verify(model);
        return model;
    }

    // Requiring the whole face to lie in the slab excludes adjacent side faces.
    private static void selectEnd(ModelNode component, String name, String x) {
        component.selection().create(name, "Box");
        component.selection(name).set("entitydim", 2);
        component.selection(name).set("condition", "inside");
        component.selection(name).set("xmin", x + "-1e-6*L");
        component.selection(name).set("xmax", x + "+1e-6*L");
        if (component.selection(name).entities().length != 1) {
            throw new IllegalStateException("Expected exactly one face at " + x);
        }
    }

    private static void verify(Model model) {
        double length = model.param().evaluate("L");
        double width = model.param().evaluate("w");
        double field = model.param().evaluate("Vapp") / length;
        double source = model.param().evaluate("sigma0") * field * field;
        double rise = source * length * length / (8 * model.param().evaluate("k0"));

        NumericalFeature center = model.result().numerical().create("center", "Interp");
        center.set("expr", new String[]{"T-Tend", "ec.Qh"});
        center.setInterpolationCoordinates(new double[][]{{length/2}, {width/2}, {width/2}});
        double[][][] values = center.getData(); // expression, solution, point
        NumericalFeature power = model.result().numerical().create("power", "IntVolume");
        power.set("expr", "ec.Qh");
        power.selection().all();

        System.out.println(ModelUtil.getComsolVersion());
        check("center_rise_K", values[0][0][0], rise, 0.005);
        check("center_source_W_m3", values[1][0][0], source, 0.001);
        check("total_power_W", power.getReal()[0][0], source * length * width * width, 0.001);
        System.out.println("JOULE_HEATING_PASS");
    }

    private static void check(String name, double value, double reference, double tolerance) {
        double error = Math.abs(value - reference) / reference;
        System.out.printf(Locale.ROOT, "%s=%.10g reference=%.10g relative_error=%.4g tolerance=%.4g%n",
                          name, value, reference, error, tolerance);
        if (!Double.isFinite(error) || error > tolerance) {
            throw new IllegalStateException("Check failed for " + name);
        }
    }
}
