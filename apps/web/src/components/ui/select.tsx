import * as React from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

export interface SelectProps extends React.SelectHTMLAttributes<HTMLSelectElement> {
  /** Optional visible label; when provided the select is wrapped in a field. */
  label?: string;
  hint?: string;
  /** Sizing/spacing classes for the wrapper; use this instead of className for widths. */
  containerClassName?: string;
}

const Select = React.forwardRef<HTMLSelectElement, SelectProps>(
  ({ className, containerClassName, children, label, hint, id, ...props }, ref) => {
    const control = (
      <div className={cn("relative flex w-full items-center", containerClassName)}>
        <select
          ref={ref}
          id={id}
          className={cn(
            "flex h-10 w-full appearance-none rounded-lg border border-input bg-card px-3.5 pr-9 text-sm text-foreground shadow-xs transition-[border-color,box-shadow] hover:border-muted-foreground/40 focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/20 disabled:cursor-not-allowed disabled:opacity-50",
            className
          )}
          {...props}
        >
          {children}
        </select>
        <ChevronDown className="pointer-events-none absolute right-3 h-4 w-4 text-muted-foreground" aria-hidden="true" />
      </div>
    );
    if (!label) return control;
    return (
      <label className="block space-y-1.5">
        <span className="block text-[13px] font-medium text-foreground">{label}</span>
        {control}
        {hint && <span className="block text-xs text-muted-foreground">{hint}</span>}
      </label>
    );
  }
);
Select.displayName = "Select";

export { Select };
