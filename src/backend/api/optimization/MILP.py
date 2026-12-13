import pyomo.environ as pyo

def optimizer_MILP(data=None):
    if not data:
        return {
            "status": "error",
            "message": "No data was passed through"
        }
    model = pyo.ConcreteModel()
    
    if not "appliances" in data:
        return {
            "status": "error",
            "message": f"appliances is a required parameter"
        }
    
    apps = set(data["appliances"])

    data_keys = ["priority", "prefered_runtime", "appliance_wattage", "available_energy"]
    for key in data_keys:
        if not key in data:
            return {
                "status": "error",
                "message": f"{key} is a required parameter"
            }
        if key != "available_energy" and apps != set(data[key].keys()):
            return {
                "status": "error",
                "message": f"{key} does not have the same keys as appliances"
            }

    for prio in data["priority"].values():
        if not 1 <= prio <= 5:
            return {
                "status": "error",
                "message": f"priorities are from 1 to 5 (including them)"
            }

    model.appliances = pyo.Set(initialize=data["appliances"])
    model.priority = pyo.Param(model.appliances, initialize=data["priority"])
    model.prefered_runtime = pyo.Param(model.appliances, initialize=lambda m,a: round(data["prefered_runtime"][a]*4))
    model.wattage = pyo.Param(model.appliances, initialize=data["appliance_wattage"])
    model.available_energy = pyo.Param(initialize=data["available_energy"])

    # TO-FIX - DONT USE PARAM USE SET{
    if "locked" in data:
        model.locked = pyo.Set(initialize=data["locked"])
    if "max_runtime" in data:
        model.max_runtime = pyo.Param(initialize=lambda m,a: round(data["max_runtime"][a]*4))
    if "min_runtime" in data:
        model.min_runtime = pyo.Param(initialize=lambda m,a: round(data["min_runtime"][a]*4))
    #}
    if "hours_to_last" in data:
       model.hours_to_last = pyo.Param(initialize=round(data["hours_to_last"] * 4))
    else:
        model.hours_to_last = pyo.Param(initialize=24 * 4)

    def seg_limit_py(a, k):
        prefered = model.prefered_runtime[a]
        hours_to_last = model.hours_to_last

        if "max_runtime" in data:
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

    if "locked" in data and data["locked"]:
        model.locked_constraint = pyo.Constraint(
            model.locked, rule=lambda m,a: m.runtime[a] == m.prefered_runtime[a]
        )
    if "max_runtime" in data:
        model.max_constraint = pyo.Constraint(
            model.max_runtime, rule=lambda m,a: m.runtime[a] <= m.max_runtime[a]
        )
    if "min_runtime" in data:
        model.min_constraint = pyo.Constraint(
            model.min_runtime, rule=lambda m,a: m.runtime[a] >= m.min_runtime[a]
        )

    model.energy_constraint = pyo.Constraint(
        rule=lambda m: sum(0.25 * m.runtime[a] * m.wattage[a] for a in m.appliances) <= m.available_energy
    )

    

    # SLOPES = {
    # 1: (1.0,  0.4,  0.10),
    # 2: (2.0,  0.9,  0.15),
    # 3: (4.0,  1.5,  0.20),
    # 4: (20.0, 15.0, 1.0),
    # 5: (100.0, 80.0, 5.0),
    # }
    # deviation_weight = 100
    
    # SLOPES = {
    # 1: (5.0,     3.0,     0.0001),
    # 2: (10.0,    8.0,     0.001),
    # 3: (100.0,   15.0,    0.005),
    # 4: (1000.0,  20.0,    0.05),
    # 5: (20000.0, 1000.0,  0.5),
    # }
    # deviation_weight = 800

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
        utility = sum(SLOPES[model.priority[a]][k] * (model.seg_runtime[a, k] / seg_limit[a, k]) for a in model.appliances for k in SEGS) - EPS * sum(0.25 * model.runtime[a] * model.wattage[a] for a in model.appliances)
        deviation = sum(model.average_deviation[p, k] for p in active_p for k in SEGS)

        return utility - deviation_weight * deviation

    model.main_objective = pyo.Objective(rule=final_obj, sense=pyo.maximize)
    
    solver = pyo.SolverFactory("highs")
    results = solver.solve(model, options={'mip_rel_gap': 1e-9, 'mip_abs_gap': 1e-9})

    print(
        pyo.value(sum(SLOPES[model.priority[a]][k] * model.seg_runtime[a, k] for a in model.appliances for k in SEGS) - EPS * sum(0.25 * model.runtime[a] * model.wattage[a] for a in model.appliances))
        ,
        pyo.value(sum(model.average_deviation[p, k] for p in active_p for k in SEGS))
        )
    
    if results.solver.termination_condition == pyo.TerminationCondition.optimal:

        optimized_runtimes = {
            appliance: pyo.value(model.runtime[appliance] / 4)
            for appliance in model.appliances
        }

        return {
            "status": "optimal",
            "runtimes": optimized_runtimes
        }

    elif results.solver.termination_condition == pyo.TerminationCondition.infeasible:
        return {
            "status": "infeasible",
            "message": "The constraints cannot all be satisfied."
        }

    else:
        return {
            "status": str(results.solver.termination_condition),
            "message": "The solver did not find an optimal solution."
    }

print(optimizer_MILP({
    "appliances": [
        "refrigerator",
        "lights",
        "router",
        "television",
        "washing_machine",
        "electric_heater"
    ],

    "priority": {
        "refrigerator": 5,
        "lights": 5,
        "router": 4,
        "television": 3,
        "washing_machine": 2,
        "electric_heater": 1
    },

    # Preferred runtime in hours
    "prefered_runtime": {
        "refrigerator": 12,
        "lights": 6,
        "router": 10,
        "television": 3,
        "washing_machine": 2,
        "electric_heater": 4
    },

    # Appliance power in watts
    "appliance_wattage": {
        "refrigerator": 150,
        "lights": 60,
        "router": 15,
        "television": 100,
        "washing_machine": 500,
        "electric_heater": 1500
    },

    # Available energy in Wh
    "available_energy": 4000,

    "hours_to_last": 24
}))