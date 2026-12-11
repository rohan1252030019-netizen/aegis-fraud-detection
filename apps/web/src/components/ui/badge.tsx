import * as React from "react";
import { cn } from "@/lib/utils";

export interface BadgeProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: "default" | "secondary" | "destructive" | "outline" | "success" | "warning" | "cyan";
}

function Badge({ className, variant = "default", ...props }: BadgeProps) {
  const variants = {
    default: "border-transparent bg-primary text-primary-foreground",
    secondary: "border-border bg-muted text-muted-foreground",
    destructive: "border-danger/25 bg-danger/[0.07] text-danger",
    outline: "border-border bg-card text-foreground",
    success: "border-success/25 bg-success/[0.07] text-success",
    warning: "border-warning/25 bg-warning/[0.07] text-warning",
    cyan: "border-info/25 bg-info/[0.07] text-info",
  };

  return (
    <div
      className={cn(
        "inline-flex h-5 items-center gap-1 rounded border px-1.5 text-2xs font-medium leading-none",
        variants[variant],
        className
      )}
      {...props}
    />
  );
}

export { Badge };
