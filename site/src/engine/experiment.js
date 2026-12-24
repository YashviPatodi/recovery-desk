// The published estimator (metrics.py) applied to fresh draws from the simulator's true odds.
export function mulberry(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Rupees above what the control group's recovery rate would predict. */
export function incremental(payments, recovered) {
  let treated = 0, treatedWon = 0, control = 0, controlWon = 0;
  payments.forEach((p, i) => {
    const won = recovered(p, i) ? p.amount : 0;
    if (p.arm === 'treated') { treated += p.amount; treatedWon += won; } else { control += p.amount; controlWon += won; }
  });
  return (treatedWon - treated * (controlWon / control)) / 100;
}

/** One rerun: every payment gets a new roll. `odds` is 'pa' (by cause) or 'pf' (fixed T+3). */
export const rerun = (payments, odds, random) =>
  incremental(payments, p => random() < (p.arm === 'treated' ? p[odds] : p.p0));

/** What the schedule is worth with luck removed. */
export const trueValue = (payments, odds) =>
  payments.reduce((sum, p) => sum + (p.arm === 'treated' ? (p[odds] - p.p0) * p.amount : 0), 0) / 100;
