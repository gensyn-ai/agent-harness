/**
 * Process-local queue for signer/wallet mutations.
 *
 * Several agents may submit live orders through this sidecar concurrently. The Delphi
 * SDK owns one signer, so quote/approval/transaction sequences must not overlap: doing so
 * can race ERC-20 approvals, reuse a pending nonce, or make both orders size from the same
 * pre-trade state. Reads remain concurrent; only state-changing routes use this queue.
 */
export class WriteQueue {
  private chain: Promise<void> = Promise.resolve();

  run<T>(fn: () => Promise<T>): Promise<T> {
    const result = this.chain.then(fn);
    // A rejected transaction must not poison the queue for every later agent.
    this.chain = result.then(
      () => undefined,
      () => undefined,
    );
    return result;
  }
}

export const walletWrites = new WriteQueue();
