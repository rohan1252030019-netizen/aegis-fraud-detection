import React from "react";
import { cn } from "@/lib/utils";

interface AegisLogoProps {
  variant?: "lockup" | "mark";
  className?: string;
  imgClassName?: string;
}

export function AegisLogo({
  variant = "lockup",
  className,
  imgClassName,
}: AegisLogoProps) {
  if (variant === "mark") {
    return (
      <span
        className={cn(
          "inline-flex shrink-0 items-center justify-center overflow-hidden rounded-md bg-[#FAF9F6] ring-1 ring-white/15 shadow-sm",
          className
        )}
      >
        <img
          src="/aegis-mark.png"
          alt="AEGIS"
          width={32}
          height={32}
          className={cn("h-full w-full object-contain", imgClassName)}
        />
      </span>
    );
  }

  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center overflow-hidden rounded-lg bg-[#FAF9F6] px-2.5 py-1 ring-1 ring-white/15 shadow-sm",
        className
      )}
    >
      <img
        src="/aegis-logo.png"
        alt="AEGIS"
        width={133}
        height={46}
        className={cn("h-7 w-auto object-contain", imgClassName)}
      />
    </span>
  );
}
