"use client";

import React, { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Check, Monitor, Moon, Sun } from "lucide-react";
import { cn } from "@/lib/utils";

export type ThemePreference = "light" | "dark" | "system";

const STORAGE_KEY = "aegis-theme";
const OPTIONS: Array<{ value: ThemePreference; label: string; icon: typeof Sun }> = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
];

function systemPrefersDark(): boolean {
  if (typeof window === "undefined") return false;
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function readPreference(): ThemePreference {
  if (typeof window === "undefined") return "system";
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === "light" || stored === "dark" || stored === "system") return stored;
  } catch {
    // storage unavailable
  }
  return "system";
}

export function resolvedTheme(preference: ThemePreference): "light" | "dark" {
  if (preference === "system") return systemPrefersDark() ? "dark" : "light";
  return preference;
}

export function applyThemePreference(preference: ThemePreference): void {
  if (typeof document === "undefined") return;
  const resolved = resolvedTheme(preference);
  const root = document.documentElement;
  root.classList.toggle("dark", resolved === "dark");
  root.dataset.themePreference = preference;
  root.style.colorScheme = resolved;
}

let listeners = new Set<() => void>();
function emitChange() {
  listeners.forEach((listener) => listener());
}

/** Reads the stored preference and reacts to storage/theme events. */
export function useThemePreference(): [ThemePreference, (next: ThemePreference) => void] {
  const [preference, setPreference] = useState<ThemePreference>("system");
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
    setPreference(readPreference());
    applyThemePreference(readPreference());

    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onSystemChange = () => {
      if (readPreference() === "system") {
        applyThemePreference("system");
        emitChange();
      }
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key === STORAGE_KEY) {
        const next = readPreference();
        setPreference(next);
        applyThemePreference(next);
        emitChange();
      }
    };
    media.addEventListener("change", onSystemChange);
    window.addEventListener("storage", onStorage);
    return () => {
      media.removeEventListener("change", onSystemChange);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  const update = (next: ThemePreference) => {
    setPreference(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // session-only fallback
    }
    applyThemePreference(next);
    emitChange();
  };

  return [mounted ? preference : "system", update];
}

function subscribe(onChange: () => void) {
  listeners.add(onChange);
  const observer = new MutationObserver(() => onChange());
  observer.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "data-theme-preference"],
  });
  return () => {
    listeners.delete(onChange);
    observer.disconnect();
  };
}

function snapshot(): string {
  if (typeof document === "undefined") return "system";
  return `${readPreference()}:${document.documentElement.classList.contains("dark") ? "dark" : "light"}`;
}

/** Three-way Light / Dark / System switcher with persisted preference. */
export function ThemeSwitcher({ className, align = "right" }: { className?: string; align?: "left" | "right" }) {
  const [preference, setPreference] = useThemePreference();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const meta = useSyncExternalStore(subscribe, snapshot, () => "system:light");
  const resolved = meta.endsWith(":dark") ? "dark" : "light";

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const current = OPTIONS.find((item) => item.value === preference) ?? OPTIONS[2];
  const CurrentIcon = resolved === "dark" ? Moon : Sun;

  return (
    <div className={cn("relative", className)} ref={rootRef}>
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Theme: ${current.label}. Change theme`}
        title={`Theme: ${current.label}`}
        className="inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-card px-2.5 text-xs font-medium text-foreground shadow-xs transition-colors hover:bg-hover"
      >
        <CurrentIcon className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
        <span className="hidden lg:inline">{current.label}</span>
      </button>
      {open && (
        <div
          role="menu"
          aria-label="Appearance"
          className={cn(
            "absolute top-11 z-50 w-44 overflow-hidden rounded-xl border border-border bg-popover p-1.5 text-popover-foreground shadow-lg animate-zoom-in",
            align === "right" ? "right-0" : "left-0"
          )}
        >
          <p className="px-2.5 pb-1.5 pt-1 text-xs font-medium text-muted-foreground">Appearance</p>
          {OPTIONS.map((option) => {
            const Icon = option.icon;
            const selected = preference === option.value;
            return (
              <button
                key={option.value}
                type="button"
                role="menuitemradio"
                aria-checked={selected}
                onClick={() => {
                  setPreference(option.value);
                  setOpen(false);
                }}
                className={cn(
                  "flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors",
                  selected ? "bg-accent text-foreground" : "text-muted-foreground hover:bg-hover hover:text-foreground"
                )}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span className="flex-1 text-left">{option.label}</span>
                {selected && <Check className="h-4 w-4 text-primary" aria-hidden="true" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
