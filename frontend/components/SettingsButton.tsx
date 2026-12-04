"use client";

import { useState } from "react";
import { Settings } from "lucide-react";
import SettingsModal from "./SettingsModal";

export default function SettingsButton() {
  const [open, setOpen] = useState(false);
  return (
    <div
      className="fixed top-4 right-4 z-10"
      onClick={() => setOpen(true)}
    >
      <div className="relative">
        <button
          onClick={(e) => {
            e.stopPropagation();
            setOpen(true);
          }}
          className="rounded-xl p-2 text-white/60 hover:text-white hover:bg-white/10 transition focus:outline-none focus:ring-2 focus:ring-brand-to focus:ring-offset-bg-ink-800"
          aria-label="Settings"
          aria-haspopup="menu"
        >
          <Settings className="h-6 w-6 text-brand-to" />
        </button>
        <SettingsModal open={open} onClose={() => setOpen(false)} />
      </div>
    </div>
  );
}