/**
 * PackForge shared domain types.
 * Units: millimetres, grams, millilitres, INR.
 */

export const PRODUCT_CATEGORIES = [
  'food', 'beverage', 'cosmetic', 'supplement', 'electronics', 'apparel', 'other',
] as const;
export type ProductCategory = (typeof PRODUCT_CATEGORIES)[number];

export const DIELINE_FAMILIES = [
  'tuck-end', 'mailer', 'shipper', 'tray', 'auto-bottom', 'two-piece',
  'sleeve', 'pouch', 'label', 'rigid',
] as const;
export type DielineFamily = (typeof DIELINE_FAMILIES)[number];
export interface BrandKit {
  id: string;
  name: string;
  logoAssetId?: string;
  palette: string[];
  fonts: string[];
  toneWords: string[];
  guidelinesDoc?: string;
}

export interface Brief {
  productName: string;
  category: ProductCategory;
  dimensions?: { lMm: number; wMm: number; hMm: number };
  fillVolumeMl?: number;
  weightG?: number;
  fragile: boolean;
  storage: StorageCondition;
  channel: SalesChannel;
}
export interface BriefStyle {
  minimalism: number;
  moodChips: string[];
  referenceImageAssetId?: string;
  styleTransferOnly: boolean;
}
export interface BriefCommercial {
  targetUnitCostInr?: number;
  quantityTiers: number[];
  launchDate?: string;
}
export interface Clarification {
  question: string;
  answer?: string;
  resolvedAt?: string;
}
export interface Brief extends BriefCommercial {
  style: BriefStyle;
  brandKitId?: string;
  freeText?: string;
  clarifications: Clarification[];
}

export const STORAGE_CONDITIONS = ["ambient", "chilled", "frozen"] as const;
export type StorageCondition = (typeof STORAGE_CONDITIONS)[number];
export const SALES_CHANNELS = ["retail_shelf", "ecomm_courier", "quick_commerce", "export"] as const;
export type SalesChannel = (typeof SALES_CHANNELS)[number];
