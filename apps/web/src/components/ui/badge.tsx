import * as React from "react";
import { cn } from "@/lib/utils";

export interface BadgeProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: "default" | "secondary" | "destructive" | "outline" | "success" | "warning" | "cyan";
}

function Badge({ className, variant = "default", ...props }: BadgeProps) {
  const variants = {
    default: "border-transparent bg-primary text-primary-foreground",
    secondary: "border-border bg-muted text-muted-foreground",
    destructive: "border-danger/25 bg-danger/10 text-danger",
    outline: "border-border bg-card text-foreground",
    success: "border-success/25 bg-success/10 text-success",
    warning: "border-warning/25 bg-warning/10 text-warning",
    cyan: "border-info/25 bg-info/10 text-info",
  };

  return (
    <div
      className={cn(
        "inline-flex h-6 items-center gap-1 rounded-full border px-2.5 text-xs font-medium leading-none",
        variants[variant],
        className
      )}
      {...props}
    />
  );
}

export { Badge };
