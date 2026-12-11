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
      "focus-ring-self inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md text-sm font-medium transition-[background-color,border-color,color,box-shadow] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-50 select-none cursor-pointer";

    const variants = {
      default: "bg-primary text-primary-foreground shadow-xs hover:bg-primary/90 active:bg-primary",
      secondary: "bg-secondary text-secondary-foreground hover:bg-accent",
      outline: "border border-input bg-card text-foreground shadow-xs hover:bg-muted",
      ghost: "text-foreground hover:bg-accent",
      destructive: "bg-destructive text-destructive-foreground shadow-xs hover:bg-destructive/90",
      link: "h-auto px-0 text-link underline-offset-4 hover:underline",
    };

    const sizes = {
      default: "h-9 px-3.5",
      sm: "h-8 px-3 text-xs",
      lg: "h-10 px-5",
      icon: "h-9 w-9",
    };

    return (
      <button
        ref={ref}
        disabled={disabled || loading}
        className={cn(baseStyles, variants[variant], sizes[size], className)}
        {...props}
      >
        {loading && <Loader2 className="h-3.5 w-3.5 animate-spin opacity-70" aria-hidden="true" />}
        {children}
      </button>
    );
  }
);

Button.displayName = "Button";

export { Button };
