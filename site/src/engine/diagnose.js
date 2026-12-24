// Port of recovery_desk/diagnose.py: ordered rules, first match wins.
const RULES = [
  [/lost or stolen|do not honour|do not honor|account is closed|frozen/i, 'HARD_DECLINE', 'r_hard_block'],
  [/blocked by issuer risk|fraud/i, 'HARD_DECLINE', 'r_risk_block'],
  [/mandate/i, 'MANDATE_LIMIT', 'r_mandate'],
  [/insufficient funds|low balance/i, 'CUSTOMER_FIXABLE', 'r_funds'],
  [/expired|not completed on time|collect request/i, 'CUSTOMER_FIXABLE', 'r_expiry'],
  [/otp|authentication fail|3ds|incorrect pin/i, 'CUSTOMER_FIXABLE', 'r_auth'],
  [/international cards|not supported|not enabled|merchant category/i, 'METHOD_MISMATCH', 'r_method'],
  [/bank server was down|temporary issue|gateway|bank or wallet/i, 'ISSUER_TRANSIENT', 'r_gateway'],
];
export function classify(reason) {
  for (const [pattern, cause, rule] of RULES) {
    const hit = pattern.exec(reason);
    if (hit) return {cause, rule, matched: hit[0]};
  }
  return {cause: 'ISSUER_TRANSIENT', rule: 'prior_no_llm', matched: null};
}
