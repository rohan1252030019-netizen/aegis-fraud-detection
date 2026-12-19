"use client";

import React from "react";
import { Dialog, type DialogProps } from "@/components/ui/dialog";

/** Accessible right-hand inspector drawer built on the shared Dialog primitive. */
export function Drawer(props: Omit<DialogProps, "side">) {
  return <Dialog {...props} side="right" />;
}
