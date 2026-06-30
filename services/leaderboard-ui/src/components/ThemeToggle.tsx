import { useEffect, useState } from "react";

type Theme = "dark" | "light";

function current(): Theme {
  return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
}

/**
 * Light/dark toggle. Writes `data-theme` on <html> (which every CSS var keys off) +
 * persists to localStorage. main.tsx applies the saved choice pre-paint so there's no flash.
 */
export function ThemeToggle({ className }: { className?: string }) {
  const [theme, setTheme] = useState<Theme>(current);
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("leaderboardTheme", theme);
    } catch {
      /* ignore */
    }
  }, [theme]);
  return (
    <button
      type="button"
      className={className ?? "theme-toggle"}
      onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
      title="Toggle light / dark"
    >
      {theme === "dark" ? "◐ Light" : "◑ Dark"}
    </button>
  );
}
