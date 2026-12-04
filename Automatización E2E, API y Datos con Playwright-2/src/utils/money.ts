import { Decimal } from "decimal.js";

Decimal.set({ precision: 34, rounding: Decimal.ROUND_HALF_EVEN });

export const MIN_TRANSFER = new Decimal("1.00");
export const MAX_TRANSFER = new Decimal("50000.00");
export const FEE_RATE = new Decimal("0.0015");

export function calculateFee(amount: Decimal | string): Decimal {
  const value = typeof amount === "string" ? new Decimal(amount) : amount;
  return value.times(FEE_RATE).toDecimalPlaces(2, Decimal.ROUND_HALF_EVEN);
}

export function totalDebited(amount: Decimal | string): Decimal {
  const value = typeof amount === "string" ? new Decimal(amount) : amount;
  return value.plus(calculateFee(value));
}

export function toMoneyString(value: Decimal | string): string {
  const decimal = typeof value === "string" ? new Decimal(value) : value;
  return decimal.toDecimalPlaces(2, Decimal.ROUND_HALF_EVEN).toFixed(2);
}
