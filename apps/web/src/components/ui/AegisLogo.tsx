import React from "react";
import { cn } from "@/lib/utils";

interface AegisLogoProps {
  variant?: "lockup" | "mark";
  className?: string;
  imgClassName?: string;
}

/** Transparent logo assets: navy ink on light surfaces, light ink in the dark theme. */
export function AegisLogo({ variant = "lockup", className, imgClassName }: AegisLogoProps) {
  const isMark = variant === "mark";
  const base = isMark ? "/aegis-mark" : "/aegis-logo";
  const size = isMark ? { width: 32, height: 32 } : { width: 133, height: 46 };
  const imgClass = cn(isMark ? "h-full w-full" : "h-7 w-auto", "object-contain", imgClassName);
  return (
    <span className={cn("inline-flex shrink-0 items-center", className)}>
      <img src={`${base}-t.png`} alt="AEGIS" {...size} className={cn(imgClass, "dark:hidden")} />
      <img src={`${base}-dark.png`} alt="AEGIS" {...size} className={cn(imgClass, "hidden dark:block")} />
    </span>
  );
}
