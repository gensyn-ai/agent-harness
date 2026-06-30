export function Loading({ what }: { what?: string }) {
  return <div className="muted pad">Loading{what ? ` ${what}` : ""}…</div>;
}

export function ErrorBox({ message }: { message: string }) {
  return <div className="errorbox">⚠ {message}</div>;
}
