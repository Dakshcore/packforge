// Live GSTIN/Udyam confirmation (BLOCKERS B8). The real government lookups are
// not built yet, so the default provider reports NOT_RUN and verification is
// refused. REGISTRY_LOOKUP=stub exists for local development and tests only.
export interface RegistryResult {
  state: "CONFIRMED" | "MISMATCH" | "NOT_RUN";
  source: string;
  detail: string;
  checkedAtIso: string;
}
export interface RegistryLookup {
  lookup(reg: { gstin: string; udyamReg: string; legalName: string }): Promise<RegistryResult>;
}

export function registryLookup(): RegistryLookup {
  const mode = process.env.REGISTRY_LOOKUP ?? "none";
  if (mode === "stub" && process.env.NODE_ENV !== "production") {
    return {
      lookup: async () => ({ state: "CONFIRMED", source: "stub", detail: "development stub - no government registry was contacted", checkedAtIso: new Date().toISOString() }),
    };
  }
  return {
    lookup: async () => ({ state: "NOT_RUN", source: "none", detail: "live GSTIN/Udyam lookup is not implemented", checkedAtIso: new Date().toISOString() }),
  };
}
