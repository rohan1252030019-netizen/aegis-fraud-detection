import * as React from "react";
import { cn } from "@/lib/utils";
import { Loader2 } from "lucide-react";

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "default" | "secondary" | "outline" | "ghost" | "destructive" | "link";
  size?: "default" | "sm" | "lg" | "icon";
  loading?: boolean;
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "default", size = "default", loading = false, disabled, children, ...props }, ref) => {
    const baseStyles =
      "focus-ring-self inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-lg text-sm font-medium transition-[background-color,border-color,color,box-shadow] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-50 select-none cursor-pointer";

    const variants = {
      default: "bg-primary text-primary-foreground shadow-xs hover:bg-primary/90 active:bg-primary/95",
      secondary: "bg-secondary text-secondary-foreground hover:bg-hover",
      outline: "border border-border bg-card text-foreground shadow-xs hover:bg-hover",
      ghost: "text-muted-foreground hover:bg-hover hover:text-foreground",
      destructive: "bg-destructive text-destructive-foreground shadow-xs hover:bg-destructive/90",
      link: "h-auto px-0 text-link underline-offset-4 hover:underline",
    };

    const sizes = {
      default: "h-10 px-4",
      sm: "h-9 px-3 text-xs",
      lg: "h-11 px-5",
      icon: "h-10 w-10",
    };

    return (
      <button
        ref={ref}
        disabled={disabled || loading}
        className={cn(baseStyles, variants[variant], sizes[size], className)}
        {...props}
      >
        {loading && <Loader2 className="h-4 w-4 animate-spin opacity-70" aria-hidden="true" />}
        {children}
      </button>
    );
  }
);
Button.displayName = "Button";

export { Button };
