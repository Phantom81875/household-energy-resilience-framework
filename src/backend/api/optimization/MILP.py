import pyomo.environ as pyo
from pyomo.opt import TerminationCondition
def optimizer_wattage(data=None):
    if not data:
        return {
            "success": False,
            "status": "invalid_input",
            "message": "No data was passed through",
            "runtimes": None
        }
    model = pyo.ConcreteModel()
    
    if not "appliances" in data:
        return {
            "success": False,
            "status": "invalid_input",
            "message": f"appliances is a required parameter",
            "runtimes": None
        }
    
    apps = set(data["appliances"])

    data_keys = ["priority", "prefered_runtime", "appliance_wattage", "available_energy"]
    for key in data_keys:
        if not key in data:
            return {
                "success": False,
                "status": "invalid_input",
                "message": f"{key} is a required parameter",
                "runtimes": None
            }
        if key != "available_energy" and apps != set(data[key].keys()):
            return {
                "success": False,
                "status": "invalid_input",
                "message": f"{key} does not have the same keys as appliances",
                "runtimes": None
            }

    for prio in data["priority"].values():
        if not 1 <= prio <= 5:
            return {
                "success": False,
                "status": "invalid_input",
                "message": "priorities are from 1 to 5 (including them)",
                "runtimes": None
            }

    model.appliances = pyo.Set(initialize=data["appliances"])
    model.priority = pyo.Param(model.appliances, initialize=data["priority"])
    model.prefered_runtime = pyo.Param(model.appliances, initialize=lambda m,a: round(data["prefered_runtime"][a]/15))
    model.wattage = pyo.Param(model.appliances, initialize=data["appliance_wattage"])
    model.available_energy = pyo.Param(initialize=data["available_energy"])

    locked = set(data.get("locked", []))
    if "locked" in data:
        locked = data["locked"]
        if not set(locked).issubset(apps):
            return {
                "success": False,
                "status": "invalid_input",
                "message": "unknown appliances found in locked list",
                "runtimes": None
            }
        model.locked = pyo.Set(initialize=locked)
    if "max_runtime" in data:
        max_runtime = {a: round(minutes / 15) for a, minutes in data["max_runtime"].items() if a not in locked}
        if not set(max_runtime.keys()).issubset(apps):
            return {
                "success": False,
                "status": "invalid_input",
                "message": "unknown appliance(s) found in max_runtime dictionary",
                "runtimes": None
            }
        model.max_runtime_apps = pyo.Set(initialize=max_runtime.keys())
        model.max_runtime = pyo.Param(model.max_runtime_apps, initialize=max_runtime)
    if "min_runtime" in data:
        min_runtime = {a: round(minutes / 15) for a, minutes in data["min_runtime"].items() if a not in locked} 
        if not set(min_runtime.keys()).issubset(apps):
            return {
                "success": False,
                "status": "invalid_input",
                "message": "unknown appliance(s) found in min_runtime dictionary",
                "runtimes": None
            }
        model.min_runtime_apps = pyo.Set(initialize=min_runtime.keys())
        model.min_runtime = pyo.Param(model.min_runtime_apps, initialize=min_runtime)
    if "hours_to_last" in data:
       model.hours_to_last = pyo.Param(initialize=round(data["hours_to_last"] / 15))
    else:
        model.hours_to_last = pyo.Param(initialize=24 * 4)

    def seg_limit_py(a, k):
        prefered = model.prefered_runtime[a]
        hours_to_last = model.hours_to_last

        if hasattr(model, "max_runtime_apps") and a in model.max_runtime_apps:
            hours_to_last = min(hours_to_last, model.max_runtime[a])

        if k == 0:
            hours = min(prefered // 2, hours_to_last)
        elif k == 1:
            hours = max(0, min(prefered, hours_to_last) - prefered//2)
        else:
            hours = max(0, hours_to_last - prefered)
        
        return hours
    
    SEGS = range(3)
    groups = {p: [a for a in model.appliances if model.priority[a] == p] for p in range(1, 6)}
    active_p = [p for p in range(1, 6) if groups[p]]
    seg_limit = {(a, k): seg_limit_py(a, k) for k in SEGS for a in model.appliances}

    model.runtime = pyo.Var(model.appliances, domain=pyo.NonNegativeIntegers)
    model.seg_runtime = pyo.Var(model.appliances, SEGS, domain=pyo.NonNegativeIntegers)
    model.deviation = pyo.Var(model.appliances, SEGS, domain=pyo.NonNegativeReals, bounds=(0, 1))

    def runtime_link(model, a):
        return sum(model.seg_runtime[a, k] for k in SEGS) == model.runtime[a]
    model.runtime_link_constraint = pyo.Constraint(model.appliances, rule=runtime_link)

    def seg_domain(m, a, k):
        if seg_limit[a, k] == 0:
            return m.seg_runtime[a, k] == 0
        return m.seg_runtime[a, k] <= seg_limit[a, k]
    model.seg_domain = pyo.Constraint(
        model.appliances, SEGS, rule=seg_domain
    )

    def avg_rule(m, p, k):
        members = [a for a in groups[p] if seg_limit[a, k] > 0]
        if not members:
            return 0.0
        return sum(m.seg_runtime[a, k] / seg_limit[a, k] for a in members) / len(members)
    model.seg_average_runtime = pyo.Expression(active_p, SEGS, rule=avg_rule)

    def dev_1(m, a, k):
        if seg_limit[a, k] == 0:
            return m.deviation[a, k] == 0
        return m.deviation[a, k] >= m.seg_average_runtime[m.priority[a], k] - (m.seg_runtime[a, k] / seg_limit[a, k])
    def dev_2(m, a, k):
        if seg_limit[a, k] == 0:
            return m.deviation[a, k] == 0
        return m.deviation[a, k] >= (m.seg_runtime[a, k] / seg_limit[a, k]) - m.seg_average_runtime[m.priority[a], k]
    

    model.deviation_constraint_1 = pyo.Constraint(model.appliances, SEGS, rule= dev_1)
    model.deviation_constraint_2 = pyo.Constraint(model.appliances, SEGS, rule= dev_2)

    def average_deviation_domain(model, p, k):
        target_appliances = [a for a in groups[p] if seg_limit[a, k] > 0]
        if not target_appliances:
            return 0.0
        return sum(model.deviation[a, k] for a in target_appliances) / len(target_appliances)
    model.average_deviation = pyo.Expression(active_p, SEGS, rule=average_deviation_domain)

    if locked:
        model.locked_constraint = pyo.Constraint(
            model.locked, rule=lambda m,a: m.runtime[a] == m.prefered_runtime[a]
        )
    if "max_runtime" in data:
        model.max_constraint = pyo.Constraint(
            model.max_runtime_apps, rule=lambda m,a: m.runtime[a] <= m.max_runtime[a]
        )
    if "min_runtime" in data:
        model.min_constraint = pyo.Constraint(
            model.min_runtime_apps, rule=lambda m,a: m.runtime[a] >= m.min_runtime[a]
        )

    model.energy_constraint = pyo.Constraint(
        rule=lambda m: sum(0.25 * m.runtime[a] * m.wattage[a] for a in m.appliances) <= m.available_energy
    )

    SLOPES = {
    1: (15.0, 10.0, 0.0005),
    2: (25.0, 18.0, 0.005),
    3: (50.0, 30.0, 0.05),
    4: (80.0, 40.0, 0.5),
    5: (100.0, 65.0, 5.0),
    }

    deviation_weight = 1

    EPS = 1e-10
    def final_obj(model):
        appliance_seg = {(a, k) for a in model.appliances for k in SEGS}
        utility = sum(SLOPES[model.priority[a]][k] * model.seg_runtime[a, k] for a, k in appliance_seg) - EPS * sum(0.25 * model.runtime[a] * model.wattage[a] for a in model.appliances)
        deviation = sum(model.average_deviation[p, k] for p in active_p for k in SEGS)

        return utility - deviation_weight * deviation

    model.main_objective = pyo.Objective(rule=final_obj, sense=pyo.maximize)
    
    solver = pyo.SolverFactory("highs")
    results = solver.solve(model, options={'mip_rel_gap': 1e-9, 'mip_abs_gap': 1e-9}, load_solutions=False)

    termination = results.solver.termination_condition
    has_solution = len(results.solution) > 0

    if has_solution:
        model.solutions.load_from(results)
        final_runtimes = {
            appliance: pyo.value(model.runtime[appliance] * 15)
            for appliance in model.appliances
        }

        if termination == pyo.TerminationCondition.optimal:
            return {
                "success": True,
                "status": "optimal",
                "message": "Optimal solution found",
                "runtimes": final_runtimes
            }
        if termination in {
            TerminationCondition.maxTimeLimit,
            TerminationCondition.maxIterations,
            TerminationCondition.feasible
        }:
            return {
                "success": True,
                "status": "feasible",
                "message": "A valid allocation was found, optimality not proven",
                "runtimes": final_runtimes
            }
    elif termination == pyo.TerminationCondition.infeasible:
        return {
            "success": False,
            "status": "infeasible",
            "message": "The constraints cannot all be satisfied.",
            "runtimes": None
        }
    else:
        return {
            "success": False,
            "status": str(results.solver.termination_condition),
            "message": "The solver did not find an optimal solution.",
            "runtimes": None
        }