/**
 * One small presence signal after genuine workspace interaction. No idle timers
 * that report a student as active forever. Timestamps stay in this tab.
 */
const MIN_INTERVAL_MS = 20_000;
const MAX_UNSENT_AGE_MS = 30_000;

export class TutorPresenceCadence {
  private latestInteraction: number | null = null;
  private nextAllowed = 0;

  noteInteraction(now: number, eligible: boolean) {
    if (eligible) this.latestInteraction = now;
  }

  clearInteraction() {
    this.latestInteraction = null;
  }

  takePulse(now: number, visible: boolean): boolean {
    if (!visible || this.latestInteraction === null || now < this.nextAllowed) return false;
    const age = now - this.latestInteraction;
    this.latestInteraction = null;
    if (age < 0 || age > MAX_UNSENT_AGE_MS) return false;
    this.nextAllowed = now + MIN_INTERVAL_MS;
    return true;
  }
}
