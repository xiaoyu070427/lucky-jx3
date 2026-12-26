// Local Qt/Python bridge. Formulas and static data live in adjacent files.
// Formal and test clients both use the standard edition; origin is not supported.
function calculateJx3boxAttributes(payloadJson) {
    const payload = JSON.parse(payloadJson);
    const args = {
        snapshot: payload.snapshot || {},
        mount: Number(payload.mount) || 0,
        setCollection: payload.setCollection || [],
        schema_client: "std",
        useHeavy: Boolean(payload.useHeavy),
        talentCode: payload.talentCode || [],
        bodyType: Number(payload.bodyType) || 0,
        level: 0
    };
    return JSON.stringify({raw: dT(args)});
}
