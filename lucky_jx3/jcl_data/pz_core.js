// JX3BOX standard-edition equipment formulas for the current attribute panel.
// Source and provenance: README.md. Short upstream symbols are deliberately retained.
// Shared helpers retain the origin tables used by their existing branches.

const {FE, LE, IE, SE, OE, pE, uE, yE, HE, fE, WE, xE, zE, DT, mT, NT, MT, UT, WT, zT, xT} = JX3BOX_DATA;

// Resolve an upstream attribute identifier.
function RE(E) {
    return FE[E];
}

// Accumulate attributes in the original order.
function BE(E, T, A) {
    (E[T] || (E[T] = 0), E[T] += A);
}

// Select a resource value, retaining upstream integer truncation.
function oE(E, T) {
    const A = ~~E || ~~T;
    return A;
}

// Apply a 1024-based coefficient with upstream rounding.
function DE(E, T, A) {
    const a = E + T, t = 1 + A / 1024;
    return Math.floor(a * t);
}

// Apply a 1000-based coefficient with upstream rounding.
function mE(E, T, A) {
    const a = E + T, t = 1 + A / 1e3;
    return Math.floor(a * t);
}

// Read an attribute, optionally retaining its fractional value.
function PE(E, T, A = !1) {
    return E[T] ? A ? E[T] : ~~E[T] : 0;
}

// Derive an attribute from a base value and coefficient.
function nE(E, T, A, a) {
    const t = PE(E, T), e = PE(A, a, !0);
    return Math.floor(t * e / 1024);
}

// Apply mount attributes and mount-specific buffs; retain shared client branches.
function cE(E, T, A, a = !1) {
    let t = {}, e = {};
    ("origin" === T ? (t = IE, e = OE) : (t = LE, e = SE), "10144" === E && a && (E = "10145"));
    const _ = t[E].skillAttributes;
    _.forEach(E => {
        const T = RE(E.ATTRIBUTE_TYPE);
        if (T && T["isValue"]) {
            const a = oE(E.param1, E.param2);
            BE(A, T.AttributeSlot, a);
        }
    });
    const i = e[E] || ({});
    Object.entries(i).forEach(([E, T]) => {
        T.forEach(E => {
            BE(A, E.slot, E.value);
        });
    });
}

// Resolve the upstream level coefficient.
function UE(E, T = "std") {
    return "std" === T ? 1540 * E : 123.2 * E * 3;
}

// Calculate refinement increments without changing rounding.
const gE = (E, T, A = "std", a) => {
    const t = "std" === A ? T * (.7 + .3 * T) / 200 : uE[T], e = T * (T + 3) / 2, _ = Math.round((E * t).toFixed(6)), i = Math.round(942 * E * e / (942 * a - 7320));
    return "std" === A ? _ : "origin" === A ? Math.max(_, i, 1) : void 0;
};

// Calculate embedding increments.
function vE(E, T, A = "std") {
    let a = 0;
    return ("std" === A ? a = T > 6 ? 1.3 * (.65 * T - 3.2) * 1355 / 27800 : .195 * T * 1355 / 27800 : (a = T > 6 ? .55 * T - 2.48 : .15 * T, a *= 12.05 / 100), Math.floor(Math.floor(E) * a));
}

// Apply permanent enchantment attributes.
function wE(E, T) {
    const A = null === E || void 0 === E ? void 0 : E.enhance;
    if (A) {
        const E = A.Attribute1ID, a = ~~A.Attribute1Value1 || ~~A.Attribute1Value2;
        (T[E] || (T[E] = 0), T[E] += a);
    }
}

// Apply embedding attributes.
function bE(E, T, A) {
    const a = null === E || void 0 === E ? void 0 : E.embedding;
    a.forEach(E => {
        if (E.level) {
            const a = E.raw[0], t = oE(E.raw[1], E.raw[3]), e = E.level;
            let _ = vE(t, e, A);
            BE(T, a, _);
        }
    });
}

// Collect base and refined equipment attributes.
function GE(E, T, A) {
    const a = ["Base1Type", "Base2Type", "Base3Type"], t = ["Base1Max", "Base2Max", "Base3Max"], e = null === E || void 0 === E ? void 0 : E.equip, _ = E.strength, i = E.magic_change;
    a.forEach((E, A) => {
        e[t[A]] && BE(T, e[E], ~~e[t[A]]);
    });
    for (const r in e) if (r.startsWith("_Magic") && e[r]) {
        const a = e[r]["attr"][0], t = oE(e[r]["attr"][1], e[r]["attr"][3]);
        let C = Math.floor(t * (((null === E || void 0 === E ? void 0 : E.GrowthLevel) || 0) + e.Level) / e.Level), l = 0;
        i && a == i.from && (l = i.from_value);
        let F = 0;
        (pE.includes(a) && _ && (F = gE(C + l, _, A, ~~e.Level)), BE(T, a, C + l + F));
    }
    if (i) {
        const E = i.to, a = i.to_value;
        let t = 0;
        (pE.includes(E) && _ && (t = gE(a, _, A, ~~e.Level)), BE(T, E, a + t));
    }
}

// Apply temporary enchantment attributes.
function VE(E, T) {
    const A = E.enchant._Attrs;
    A && A.forEach(E => {
        const A = E[0], a = oE(E[1], E[2]);
        BE(T, A, a);
    });
}

// Apply body-type base attributes; retain shared client branches.
function QE(E, T, A) {
    let a = {}, t = fE[A];
    (a = "origin" === T ? HE : yE, Object.entries(a[t]).forEach(([T, A]) => {
        BE(E, T, A);
    }));
}

// Apply the upstream level bonus table.
function ZE(E, T, A) {
    let a = {}, t = xE[A];
    (a = WE, Object.entries(a[t]).forEach(([T, A]) => {
        BE(E, T, A);
    }));
}

// Build the standard-edition character panel in the original sequence.
function jE(E) {
    let T = {}, A = {};
    return (XE(E, T, A), JE(E, T, A), qE(E, T, A), $E(E, T, A), ET(E, T, A), TT(E, T, A), AT(E, T, A), aT(E, T, A), tT(E, T, A), eT(E, T, A), _T(E, T, A), iT(E, T, A), CT(E, T, A), lT(E, T, A), FT(E, T, A), RT(E, T, A), LT(E, T, A), IT(E, T, A), ST(E, T, A), OT(E, T, A), BT(E, T, A), oT(E, T, A), T);
}

// Vitality and maximum health.
function XE(E, T, A) {
    let a = DE(PE(E, "atBasePotentialAdd"), PE(E, "atVitalityBase"), PE(E, "atVitalityBasePercentAdd"));
    (BE(T, "Vitality", a), BE(A, "atVitality", a));
    let t = 10 * a, e = t + PE(E, "atMaxLifeBase"), _ = DE(DE(e, 0, PE(E, "atMaxLifePercentAdd")), PE(E, "atMaxLifeAdditional"), PE(E, "atFinalMaxLifeAddPercent")) + nE(A, "atVitality", E, "atVitalityToMaxLifeCof");
    BE(T, "MaxHealth", _);
}

// Agility.
function JE(E, T, A) {
    let a = DE(PE(E, "atBasePotentialAdd"), PE(E, "atAgilityBase"), PE(E, "atAgilityBasePercentAdd"));
    (BE(T, "Agility", a), BE(A, "atAgility", a));
}

// Spirit.
function qE(E, T, A) {
    let a = DE(PE(E, "atBasePotentialAdd"), PE(E, "atSpiritBase"), PE(E, "atSpiritBasePercentAdd"));
    (BE(T, "Spirit", a), BE(A, "atSpirit", a));
}

// Spunk.
function $E(E, T, A) {
    let a = DE(PE(E, "atBasePotentialAdd"), PE(E, "atSpunkBase"), PE(E, "atSpunkBasePercentAdd"));
    (BE(T, "Spunk", a), BE(A, "atSpunk", a));
}

// Strength.
function ET(E, T, A) {
    let a = DE(PE(E, "atBasePotentialAdd"), PE(E, "atStrengthBase"), PE(E, "atStrengthBasePercentAdd"));
    (BE(T, "Strength", a), BE(A, "atStrength", a));
}

// Physical and magical attack power.
function TT(E, T, A) {
    let a = PE(E, "atPhysicsAttackPowerBase") + nE(A, "atStrength", E, "atSystemStrengthToPhysicsAttackPowerCof");
    BE(T, "PhysicsAttackPowerBase", a);
    const t = DE(a, 0, PE(E, "atPhysicsAttackPowerPercent")), e = nE(A, "atStrength", E, "atStrengthToPhysicsAttackPowerCof") + nE(A, "atAgility", E, "atAgilityToPhysicsAttackPowerCof") + nE(A, "atSpirit", E, "atSpiritToPhysicsAttackPowerCof") + nE(A, "atSpunk", E, "atSpunkToPhysicsAttackPowerCof") + nE(A, "atVitality", E, "atVitalityToPhysicsAttackPowerCof");
    let _ = t + e;
    (BE(T, "PhysicsAttackPower", _), BE(A, "atPhysicsAttackPower", _));
    let i = PE(E, "atLunarAttackPowerBase") + PE(E, "atSolarAndLunarAttackPowerBase") + nE(A, "atSpunk", E, "atSystemSpunkToLunarAttackPowerCof") + PE(E, "atMagicAttackPowerBase");
    BE(T, "LunarAttackPowerBase", i);
    const r = DE(i, 0, PE(E, "atLunarAttackPowerPercent")), C = nE(A, "atSpunk", E, "atSpunkToLunarAttackPowerCof") + nE(A, "atSpunk", E, "atSpunkToSolarAndLunarAttackPowerCof") + nE(A, "atSpirit", E, "atSpiritToLunarAttackPowerCof") + nE(A, "atVitality", E, "atVitalityToLunarAttackPowerCof");
    let l = r + C;
    (BE(T, "LunarAttackPower", l), BE(A, "atLunarAttackPower", l));
    let F = PE(E, "atSolarAttackPowerBase") + PE(E, "atSolarAndLunarAttackPowerBase") + nE(A, "atSpunk", E, "atSystemSpunkToSolarAttackPowerCof") + PE(E, "atMagicAttackPowerBase");
    BE(T, "SolarAttackPowerBase", F);
    const R = DE(F, 0, PE(E, "atSolarAttackPowerPercent")), L = nE(A, "atSpunk", E, "atSpunkToSolarAttackPowerCof") + nE(A, "atSpunk", E, "atSpunkToSolarAndLunarAttackPowerCof") + nE(A, "atSpirit", E, "atSpiritToSolarAttackPowerCof") + nE(A, "atVitality", E, "atVitalityToSolarAttackPowerCof");
    let I = R + L;
    (BE(T, "SolarAttackPower", I), BE(A, "atSolarAttackPower", I));
    let S = PE(E, "atNeutralAttackPowerBase") + nE(A, "atSpunk", E, "atSystemSpunkToNeutralAttackPowerCof") + PE(E, "atMagicAttackPowerBase");
    BE(T, "NeutralAttackPowerBase", S);
    const O = DE(S, 0, PE(E, "atNeutralAttackPowerPercent")), B = nE(A, "atSpunk", E, "atSpunkToNeutralAttackPowerCof") + nE(A, "atSpirit", E, "atSpiritToNeutralAttackPowerCof") + nE(A, "atVitality", E, "atVitalityToNeutralAttackPowerCof");
    let o = O + B;
    (BE(T, "NeutralAttackPower", o), BE(A, "atNeutralAttackPower", o));
    let D = PE(E, "atPoisonAttackPowerBase") + nE(A, "atSpunk", E, "atSystemSpunkToPoisonAttackPowerCof") + PE(E, "atMagicAttackPowerBase");
    BE(T, "PoisonAttackPowerBase", D);
    const m = DE(D, 0, PE(E, "atPoisonAttackPowerPercent")), P = nE(A, "atSpunk", E, "atSpunkToPoisonAttackPowerCof") + nE(A, "atSpirit", E, "atSpiritToPoisonAttackPowerCof") + nE(A, "atVitality", E, "atVitalityToPoisonAttackPowerCof");
    let n = m + P;
    (BE(T, "PoisonAttackPower", n), BE(A, "atPoisonAttackPower", n));
}

// Healing power.
function AT(E, T, A) {
    let a = PE(E, "atTherapyPowerBase");
    BE(T, "TherapyPowerBase", a);
    const t = DE(a, 0, PE(E, "atTherapyPowerPercent")), e = nE(A, "atVitality", E, "atVitalityToTherapyPowerCof") + nE(A, "atLunarAttackPower", E, "atLunarAttackPowerToTherapyPowerCof") + nE(A, "atNeutralAttackPower", E, "atNeutralAttackPowerToTherapyPowerCof") + nE(A, "atSpirit", E, "atSpiritToTherapyPowerCof");
    let _ = t + e;
    (BE(T, "TherapyPower", _), BE(A, "atTherapyPower", _), BE(T, "TherapyPowerPerSecondUp", _ / 10), BE(T, "TherapyPowerFinal", _));
}

// Critical strike ratings and percentages.
function aT(E, T, A) {
    let a = PE(E, "atPhysicsCriticalStrike") + PE(E, "atAllTypeCriticalStrike") + nE(A, "atAgility", E, "atAgilityToPhysicsCriticalStrikeCof") + nE(A, "atStrength", E, "atStrengthToPhysicsCriticalStrikeCof") + nE(A, "atSpirit", E, "atSpiritToPhysicsCriticalStrikeCof") + nE(A, "atSpunk", E, "atSpunkToPhysicsCriticalStrikeCof") + nE(A, "atAgility", E, "atSystemAgilityToPhysicsCriticalStrikeCof");
    (BE(T, "PhysicsCriticalStrike", a), BE(A, "atPhysicsCriticalStrike", a));
    let t = DE(a, 0, 0), e = t / (zE.bw * zE.UE) + PE(E, "atPhysicsCriticalStrikeBaseRate") / 1e4;
    BE(T, "PhysicsCriticalStrikeRate", e);
    let _ = PE(E, "atLunarCriticalStrike") + PE(E, "atAllTypeCriticalStrike") + PE(E, "atMagicCriticalStrike") + PE(E, "atSolarAndLunarCriticalStrike") + nE(A, "atVitality", E, "atVitalityToMagicCriticalStrikeCof") + nE(A, "atSpirit", E, "atSpiritToLunarCriticalStrikeCof") + nE(A, "atSpunk", E, "atSpunkToSolarAndLunarCriticalStrikeCof") + nE(A, "atSpirit", E, "atSystemSpiritToLunarCriticalStrikeCof");
    (BE(T, "LunarCriticalStrike", _), BE(A, "atLunarCriticalStrike", _));
    let i = _ / (zE.bw * zE.UE) + PE(E, "atLunarCriticalStrikeBaseRate") / 1e4;
    BE(T, "LunarCriticalStrikeRate", i);
    let r = PE(E, "atSolarCriticalStrike") + PE(E, "atAllTypeCriticalStrike") + PE(E, "atMagicCriticalStrike") + PE(E, "atSolarAndLunarCriticalStrike") + nE(A, "atVitality", E, "atVitalityToMagicCriticalStrikeCof") + nE(A, "atSpirit", E, "atSpiritToSolarCriticalStrikeCof") + nE(A, "atSpunk", E, "atSpunkToSolarCriticalStrikeCof") + nE(A, "atSpunk", E, "atSpunkToSolarAndLunarCriticalStrikeCof") + nE(A, "atSpirit", E, "atSystemSpiritToSolarCriticalStrikeCof");
    (BE(T, "SolarCriticalStrike", r), BE(A, "atSolarCriticalStrike", r));
    let C = r / (zE.bw * zE.UE) + PE(E, "atSolarCriticalStrikeBaseRate") / 1e4;
    BE(T, "SolarCriticalStrikeRate", C);
    let l = PE(E, "atNeutralCriticalStrike") + PE(E, "atAllTypeCriticalStrike") + PE(E, "atMagicCriticalStrike") + nE(A, "atVitality", E, "atVitalityToMagicCriticalStrikeCof") + nE(A, "atSpirit", E, "atSpiritToNeutralCriticalStrikeCof") + nE(A, "atSpunk", E, "atSpunkToNeutralCriticalStrikeCof") + nE(A, "atSpirit", E, "atSystemSpiritToNeutralCriticalStrikeCof");
    (BE(T, "NeutralCriticalStrike", l), BE(A, "atNeutralCriticalStrike", l));
    let F = l / (zE.bw * zE.UE) + PE(E, "atNeutralCriticalStrikeBaseRate") / 1e4;
    BE(T, "NeutralCriticalStrikeRate", F);
    let R = PE(E, "atPoisonCriticalStrike") + PE(E, "atAllTypeCriticalStrike") + PE(E, "atMagicCriticalStrike") + nE(A, "atVitality", E, "atVitalityToMagicCriticalStrikeCof") + nE(A, "atSpirit", E, "atSpiritToPoisonCriticalStrikeCof") + nE(A, "atSpunk", E, "atSpunkToPoisonCriticalStrikeCof") + nE(A, "atSpirit", E, "atSystemSpiritToPoisonCriticalStrikeCof");
    (BE(T, "PoisonCriticalStrike", R), BE(A, "atPoisonCriticalStrike", R));
    let L = R / (zE.bw * zE.UE) + PE(E, "atPoisonCriticalStrikeBaseRate") / 1e4;
    BE(T, "PoisonCriticalStrikeRate", L);
}

// Critical damage ratings and percentages.
function tT(E, T, A) {
    let a = PE(E, "atPhysicsCriticalDamagePowerBase") + PE(E, "atAllTypeCriticalDamagePowerBase") + nE(A, "atSpunk", E, "atSpunkToPhysicsCriticalDamagePowerCof") + nE(A, "atAgility", E, "atAgilityToPhysicsCriticalDamagePowerCof") + nE(A, "atStrength", E, "atStrengthToPhysicsCriticalDamagePowerCof") + nE(A, "atSpirit", E, "atSpiritToPhysicsCriticalDamagePowerCof");
    BE(T, "PhysicsCriticalDamagePower", a);
    let t = DE(a, 0, PE(E, "atPhysicsCriticalDamagePowerPercent")), e = mE(t, 0, PE(E, "atPhysicsCriticalDamagePowerBaseKiloNumRate")), _ = zE.ZX + 1 + e / (zE.c$ * zE.UE);
    (BE(T, "PhysicsCriticalDamagePowerPercent", _), BE(A, "atPhysicsCriticalDamagePower", _));
    let i = PE(E, "atLunarCriticalDamagePowerBase") + PE(E, "atMagicCriticalDamagePowerBase") + PE(E, "atAllTypeCriticalDamagePowerBase") + PE(E, "atSolarAndLunarCriticalDamagePowerBase") + nE(A, "atSpirit", E, "atSpiritToLunarCriticalDamagePowerCof") + nE(A, "atSpunk", E, "atSpunkToSolarAndLunarCriticalDamagePowerCof");
    BE(T, "LunarCriticalDamagePower", i);
    let r = DE(i, 0, PE(E, "atLunarCriticalDamagePowerPercent")), C = mE(r, 0, PE(E, "atLunarCriticalDamagePowerBaseKiloNumRate")), l = zE.ZX + 1 + C / (zE.c$ * zE.UE) + PE(E, "atMagicCriticalDamagePowerBaseKiloNumRate") / 1e3;
    (BE(T, "LunarCriticalDamagePowerPercent", l), BE(A, "atLunarCriticalDamagePower", l));
    let F = PE(E, "atSolarCriticalDamagePowerBase") + PE(E, "atMagicCriticalDamagePowerBase") + PE(E, "atAllTypeCriticalDamagePowerBase") + PE(E, "atSolarAndLunarCriticalDamagePowerBase") + nE(A, "atSpirit", E, "atSpiritToSolarCriticalDamagePowerCof") + nE(A, "atSpunk", E, "atSpunkToSolarAndLunarCriticalDamagePowerCof");
    BE(T, "SolarCriticalDamagePower", F);
    let R = DE(F, 0, PE(E, "atSolarCriticalDamagePowerPercent")), L = mE(R, 0, PE(E, "atSolarCriticalDamagePowerBaseKiloNumRate")), I = zE.ZX + 1 + L / (zE.c$ * zE.UE) + PE(E, "atMagicCriticalDamagePowerBaseKiloNumRate") / 1e3;
    (BE(T, "SolarCriticalDamagePowerPercent", I), BE(A, "atSolarCriticalDamagePower", I));
    let S = PE(E, "atNeutralCriticalDamagePowerBase") + PE(E, "atMagicCriticalDamagePowerBase") + PE(E, "atAllTypeCriticalDamagePowerBase") + nE(A, "atSpirit", E, "atSpiritToNeutralCriticalDamagePowerCof");
    BE(T, "NeutralCriticalDamagePower", S);
    let O = DE(S, 0, PE(E, "atNeutralCriticalDamagePowerPercent")), B = mE(O, 0, PE(E, "atNeutralCriticalDamagePowerBaseKiloNumRate")), o = zE.ZX + 1 + B / (zE.c$ * zE.UE) + PE(E, "atMagicCriticalDamagePowerBaseKiloNumRate") / 1e3;
    (BE(T, "NeutralCriticalDamagePowerPercent", o), BE(A, "atNeutralCriticalDamagePower", o));
    let D = PE(E, "atPoisonCriticalDamagePowerBase") + PE(E, "atMagicCriticalDamagePowerBase") + PE(E, "atAllTypeCriticalDamagePowerBase") + nE(A, "atSpirit", E, "atSpiritToPoisonCriticalDamagePowerCof");
    BE(T, "PoisonCriticalDamagePower", D);
    let m = DE(D, 0, PE(E, "atPoisonCriticalDamagePowerPercent")), P = mE(m, 0, PE(E, "atPoisonCriticalDamagePowerBaseKiloNumRate")), n = zE.ZX + 1 + P / (zE.c$ * zE.UE) + PE(E, "atMagicCriticalDamagePowerBaseKiloNumRate") / 1e3;
    (BE(T, "PoisonCriticalDamagePowerPercent", n), BE(A, "atPoisonCriticalDamagePower", n));
}

// Defense penetration ratings and percentages.
function eT(E, T, A) {
    let a = PE(E, "atPhysicsOvercomeBase") + nE(A, "atStrength", E, "atSystemStrengthToPhysicsOvercomeCof");
    BE(T, "PhysicsOvercomeBase", a);
    let t = a + nE(A, "atStrength", E, "atStrengthToPhysicsOvercomeCof") + nE(A, "atAgility", E, "atAgilityToPhysicsOvercomeCof") + nE(A, "atVitality", E, "atVitalityToatPhysicsOverComeCof");
    BE(T, "PhysicsOvercome", t);
    let e = DE(t, 0, PE(E, "atPhysicsOvercomePercent")) / (zE._C * zE.UE);
    (BE(T, "PhysicsOvercomePercent", e), BE(A, "atPhysicsOvercomePercent", e));
    let _ = PE(E, "atLunarOvercomeBase") + PE(E, "atSolarAndLunarOvercomeBase") + PE(E, "atMagicOvercome") + nE(A, "atSpunk", E, "atSystemSpunkToLunarOvercomeCof");
    BE(T, "LunarOvercomeBase", _);
    let i = _ + nE(A, "atVitality", E, "atVitalityToMagicOverComeCof");
    BE(T, "LunarOvercome", i);
    let r = DE(i, 0, PE(E, "atLunarOvercomePercent")) / (zE._C * zE.UE);
    (BE(T, "LunarOvercomePercent", r), BE(A, "atLunarOvercomePercent", r));
    let C = PE(E, "atSolarOvercomeBase") + PE(E, "atSolarAndLunarOvercomeBase") + PE(E, "atMagicOvercome") + nE(A, "atSpunk", E, "atSystemSpunkToSolarOvercomeCof");
    BE(T, "SolarOvercomeBase", C);
    let l = C + nE(A, "atVitality", E, "atVitalityToMagicOverComeCof");
    BE(T, "SolarOvercome", l);
    let F = DE(l, 0, PE(E, "atSolarOvercomePercent")) / (zE._C * zE.UE);
    (BE(T, "SolarOvercomePercent", F), BE(A, "atSolarOvercomePercent", F));
    let R = PE(E, "atNeutralOvercomeBase") + PE(E, "atMagicOvercome") + nE(A, "atSpunk", E, "atSystemSpunkToNeutralOvercomeCof");
    BE(T, "NeutralOvercomeBase", R);
    let L = R + nE(A, "atSpunk", E, "atSpunkToNeutralOvercomeCof") + nE(A, "atVitality", E, "atVitalityToMagicOverComeCof");
    BE(T, "NeutralOvercome", L);
    let I = DE(L, 0, PE(E, "atNeutralOvercomePercent")) / (zE._C * zE.UE);
    (BE(T, "NeutralOvercomePercent", I), BE(A, "atNeutralOvercomePercent", I));
    let S = PE(E, "atPoisonOvercomeBase") + PE(E, "atMagicOvercome") + nE(A, "atSpunk", E, "atSystemSpunkToPoisonOvercomeCof");
    BE(T, "PoisonOvercomeBase", S);
    let O = S + nE(A, "atSpirit", E, "atSpiritToPoisonOvercomeCof") + nE(A, "atVitality", E, "atVitalityToMagicOverComeCof");
    BE(T, "PoisonOvercome", O);
    let B = DE(O, 0, PE(E, "atPoisonOvercomePercent")) / (zE._C * zE.UE);
    (BE(T, "PoisonOvercomePercent", B), BE(A, "atPoisonOvercomePercent", B));
}

// Haste.
function _T(E, T, A) {
    let a = PE(E, "atHasteBase");
    (BE(T, "Haste", a), BE(A, "atHaste", a));
    let t = a / (zE.g2 * zE.UE) + PE(E, "atHasteBasePercentAdd") / 1024;
    BE(T, "BaseHastePercent", t);
    let e = Math.floor(1024 * t) / 1024;
    (BE(T, "HastePercent", e), BE(T, "HasteForAttackPercent", e));
    let _ = 1 - 1 / (1 + Math.max(Math.floor(1024 * e) / 1024));
    BE(T, "FinelChannelTimePercent", _);
}

// Strain.
function iT(E, T, A) {
    let a = DE(PE(E, "atStrainBase"), Math.floor(3 * PE(E, "atPVXAllRound") / 2), PE(E, "atStrainPercent"));
    BE(T, "Strain", a);
    let t = a / (zE.mu * zE.UE) + PE(E, "atStrainRate");
    (BE(T, "StrainPercent", t), BE(A, "atStrain", t));
}

// Physical defense.
function CT(E, T, A) {
    let a = PE(E, "atPhysicsShieldBase");
    BE(T, "PhysicsShieldBase", a);
    let t = DE(a, 0, PE(E, "atPhysicsShieldPercent")) + PE(E, "atPhysicsShieldAdditional") + nE(A, "atVitality", E, "atVitalityToPhysicsShieldCof");
    BE(T, "PhysicsShield", t);
    let e = t / (t + zE.cT * zE.UE);
    BE(T, "PhysicsShieldPercent", e);
}

// Magical defense.
function lT(E, T, A) {
    let a = PE(E, "atMagicShield") + PE(E, "atLunarMagicShieldBase");
    BE(T, "LunarShieldBase", a);
    let t = DE(a, 0, PE(E, "atLunarMagicShieldPercent")) + nE(A, "atVitality", E, "atVitalityToMagicShieldCof") + nE(A, "atSpirit", E, "atSpiritToLunarMagicShieldCof");
    BE(T, "LunarShield", t);
    let e = t / (t + zE.Uk * zE.UE);
    BE(T, "LunarShieldPercent", e);
    let _ = PE(E, "atMagicShield") + PE(E, "atSolarMagicShieldBase");
    BE(T, "SolarShieldBase", _);
    let i = DE(_, 0, PE(E, "atSolarMagicShieldPercent")) + nE(A, "atVitality", E, "atVitalityToMagicShieldCof") + nE(A, "atSpirit", E, "atSpiritToSolarMagicShieldCof");
    BE(T, "SolarShield", i);
    let r = i / (i + zE.Uk * zE.UE);
    BE(T, "SolarShieldPercent", r);
    let C = PE(E, "atMagicShield") + PE(E, "atNeutralMagicShieldBase");
    BE(T, "NeutralShieldBase", C);
    let l = DE(C, 0, PE(E, "atNeutralMagicShieldPercent")) + nE(A, "atVitality", E, "atVitalityToMagicShieldCof") + nE(A, "atSpirit", E, "atSpiritToNeutralMagicShieldCof");
    BE(T, "NeutralShield", l);
    let F = l / (l + zE.Uk * zE.UE);
    BE(T, "NeutralShieldPercent", F);
    let R = PE(E, "atMagicShield") + PE(E, "atPoisonMagicShieldBase");
    BE(T, "PoisonShieldBase", R);
    let L = DE(R, 0, PE(E, "atPoisonMagicShieldPercent")) + nE(A, "atVitality", E, "atVitalityToMagicShieldCof") + nE(A, "atSpirit", E, "atSpiritToPoisonMagicShieldCof");
    BE(T, "PoisonShield", L);
    let I = L / (L + zE.Uk * zE.UE);
    BE(T, "PoisonShieldPercent", I);
}

// Dodge.
function FT(E, T, A) {
    let a = PE(E, "atDodge") + nE(A, "atVitality", E, "atVitalityToDodgeCof") + nE(A, "atAgility", E, "atAgilityToDodgeCof"), t = mE(a, 0, 0);
    BE(T, "Dodge", t);
    let e = t / (t + zE.X9 * zE.UE) + PE(E, "atDodgeBaseRate") / 1e4;
    BE(T, "DodgePercent", e);
}

// Parry.
function RT(E, T, A) {
    let a = PE(E, "atParryBase") + nE(A, "atVitality", E, "atVitalityToParryCof") + nE(A, "atAgility", E, "atAgilityToParryCof"), t = mE(a, 0, 0), e = DE(t, 0, PE(E, "atParryPercent"));
    BE(T, "Parry", e);
    let _ = e / (e + zE.ok * zE.UE) + PE(E, "atParryBaseRate") / 1e4 + .03;
    BE(T, "ParryPercent", _);
}

// Parry value.
function LT(E, T, A) {
    let a = PE(E, "atParryValueBase") + nE(A, "atVitality", E, "atVitalityToParryValueCof") + nE(A, "atAgility", E, "atAgilityToParryValueCof"), t = DE(a, 0, PE(E, "atParryValuePercent"));
    BE(T, "ParryValue", t);
}

// Toughness.
function IT(E, T, A) {
    let a = mE(PE(E, "atToughnessBase"), 0, PE(E, "atToughnessBaseRate")), t = DE(a, 0, PE(E, "atToughnessPercent"));
    BE(T, "Toughness", t);
    let e = t / (zE.qu * zE.UE);
    BE(T, "ToughnessDefCriticalPercent", e);
    let _ = t / (zE.$f * zE.UE);
    BE(T, "ToughnessDecirDamagePercent", _);
}

// Critical damage reduction.
function ST(E, T, A) {
    let a = DE(PE(E, "atDecriticalDamagePowerBase"), PE(E, "atPVXAllRound"), PE(E, "atDecriticalDamagePowerPercent"));
    BE(T, "DecriticalDamage", a);
    let t = a / (zE.V7 * zE.UE + a) + PE(E, "atDecriticalDamagePowerBaseKiloNumRate") / 1024;
    BE(T, "DecriticalDamagePercent", t);
}

// All-round attribute conversions.
function OT(E, T, A) {
    let a = PE(E, "atPVXAllRound");
    (BE(T, "PVXAllRound", a), BE(T, "PVXAllRoundtoStrain", Math.floor(3 * a / 2)), BE(T, "PVXAllRoundtoDecriticalDamage", a));
}

// Weapon speed and damage.
function BT(E, T, A) {
    (BE(T, "MeleeWeaponAttackSpeed", PE(E, "atMeleeWeaponAttackSpeedBase")), BE(T, "MeleeWeaponDamage", PE(E, "atMeleeWeaponDamageBase")), BE(T, "MeleeWeaponDamageRand", PE(E, "atMeleeWeaponDamageRand")));
}

// Threat coefficient.
function oT(E, T, A) {
    BE(T, "ActiveThreatCoefficient", PE(E, "atActiveThreatCoefficient"));
}

// Apply system conversion coefficients; retain shared client branches.
function PT(E, T) {
    let A = {};
    (A = "origin" === T ? mT : DT, Object.entries(A).forEach(([T, A]) => {
        BE(E, T, A);
    }));
}

// Apply the active weapon stone after checking embedding requirements.
function nT(E, T, A = !1) {
    const a = E[A ? "TERTIARY_WEAPON" : "PRIMARY_WEAPON"]["stone"];
    if (a) {
        const A = cT(E), t = pT(A, a);
        t.forEach(E => {
            E.active && BE(T, E.attr, E.value);
        });
    }
}

// Count embedded stones and total stone levels.
function cT(E) {
    let T = 0, A = 0;
    return (Object.values(E).forEach(E => {
        ((null === E || void 0 === E ? void 0 : E.embedding) || []).forEach(E => {
            (null === E || void 0 === E ? void 0 : E.level) > 0 && (T += 1, A += E.level);
        });
    }), {
        totalCount: T,
        totalLevel: A
    });
}

// Resolve weapon-stone activation conditions.
function pT(E, T) {
    return T ? [{
        attr: T.Attribute1ID,
        active: E.totalCount >= ~~T.DiamondCount1 && E.totalLevel >= ~~T.DiamondIntensity1,
        value: ~~T.Attribute1Value1
    }, {
        attr: T.Attribute2ID,
        active: E.totalCount >= ~~T.DiamondCount2 && E.totalLevel >= ~~T.DiamondIntensity2,
        value: ~~T.Attribute2Value1
    }, {
        attr: T.Attribute3ID,
        active: E.totalCount >= ~~T.DiamondCount3 && E.totalLevel >= ~~T.DiamondIntensity3,
        value: ~~T.Attribute3Value1
    }] : [];
}

// Apply equipment-set bonuses.
function sT(E, T) {
    T.forEach(function (T, A, a) {
        const t = T.count, e = T.setData;
        if (t >= 2) for (let _ = 2; _ <= t; _++) {
            const T = e[`${_}_1`];
            if (T) {
                const A = T["attr"][0], a = oE(T["attr"][1], T["attr"][3]);
                BE(E, A, a);
            }
            const A = e[`${_}_2`];
            if (A) {
                const T = A["attr"][0], a = oE(A["attr"][1], A["attr"][3]);
                BE(E, T, a);
            }
        }
    });
}

// Apply standard-edition talents.
function uT(E, T, A) {
    const a = A.map(E => E.id), t = NT[T];
    t && a && t.forEach(T => {
        a.includes(T.skill_id) && T.value.forEach(T => {
            const A = Object.keys(T)[0], a = Object.values(T)[0];
            BE(E, A, a);
        });
    });
}

// Apply non-tank baseline adjustments.
function gT(E, T) {
    UT.indexOf(String(T)) >= 0 || Object.entries(MT).forEach(([T, A]) => {
        BE(E, T, A);
    });
}

// Resolve the primary attribute selected by an adaptive mount.
function ZT(E) {
    const T = LE[E].skillAttributes, A = T.find(E => "ADAPT_ATTRIBUTE_TYPE" === E.ATTRIBUTE_TYPE);
    if (!A) return;
    const a = A.param1;
    if (a !== xT) throw new Error(`Unsupported adaptive attribute type: ${a}`);
    const t = WT[E], e = `at${t}Base`;
    return zT.includes(e) ? e : void 0;
}

// Move the highest non-primary equipment attribute while retaining body bases.
function jT(E, T, A) {
    let a, t;
    return (zT.forEach(e => {
        if (e === T) return;
        const _ = PE(E, e) - PE(A, e);
        (!a || _ > t) && (a = e, t = _);
    }), a && t && (BE(E, a, -t), BE(E, T, t)), E);
}

// Adapt equipment primary attributes before building the character panel.
function XT(E, T, A, a) {
    const t = ZT(T);
    if (!t) return E;
    const e = {};
    return (QE(e, A, a), jT(E, t, e));
}

// Standard-edition calculation pipeline shared by JCL and role statistics.
function dT({snapshot: E, mount: T, setCollection: A, schema_client: a = "std", useHeavy: t = !1, talentCode: e = [], level: _ = 0}) {
    let i = {};
    const r = 0;
    return (Object.entries(E).forEach(([E, T]) => {
        null !== T && void 0 !== T && T.equip && (!t && "TERTIARY_WEAPON" === E || t && "PRIMARY_WEAPON" === E || (GE(T, i, a), bE(T, i, a), wE(T, i), VE(T, i)));
    }), sT(i, A), nT(E, i, t), PT(i, "std"), cE(T, "std", i, t), gT(i, T), uT(i, T, e), QE(i, a, r), ZE(i, a, _), XT(i, T, a, r), jE(i));
}
