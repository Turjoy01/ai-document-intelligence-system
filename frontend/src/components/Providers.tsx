"use client";

import React, { createContext, useCallback, useContext, useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, X } from "lucide-react";
import { ProblemError } from "@/lib/api";

interface ToastItem {
  id: string;
  kind: "error" | "success" | "info";
  title: string;
  message?: string;
  code?: string;
}

interface ToastContextValue {
  pushToast: (toast: Omit<ToastItem, "id">) => void;
  pushError: (err: unknown, fallbackTitle?: string) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast must be used within Providers");
  return ctx;
}

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 10_000,
            retry: 1,
            refetchOnWindowFocus: false,
          },
        },
      })
  );

  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismiss = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback((toast: Omit<ToastItem, "id">) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    setToasts((prev) => [...prev.slice(-4), { ...toast, id }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 6000);
  }, []);

  const pushError = useCallback(
    (err: unknown, fallbackTitle = "Operation failed") => {
      if (err instanceof ProblemError) {
        pushToast({
          kind: "error",
          title: fallbackTitle,
          message: err.detail,
          code: err.error_code,
        });
      } else if (err instanceof Error) {
        pushToast({ kind: "error", title: fallbackTitle, message: err.message });
      } else {
        pushToast({ kind: "error", title: fallbackTitle });
      }
    },
    [pushToast]
  );

  return (
    <QueryClientProvider client={queryClient}>
      <ToastContext.Provider value={{ pushToast, pushError }}>
        {children}
        <div
          aria-live="polite"
          className="fixed bottom-4 right-4 z-50 flex w-96 max-w-[calc(100vw-2rem)] flex-col gap-2"
        >
          {toasts.map((t) => (
            <div
              key={t.id}
              role="alert"
              className={`flex items-start gap-3 rounded-lg border p-3 shadow-lg ${
                t.kind === "error"
                  ? "border-red-200 bg-red-50 text-red-900"
                  : t.kind === "success"
                    ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                    : "border-slate-200 bg-white text-slate-900"
              }`}
            >
              {t.kind === "error" ? (
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
              ) : (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
              )}
              <div className="min-w-0 flex-1 text-sm">
                <div className="flex items-center gap-2 font-medium">
                  <span>{t.title}</span>
                  {t.code && (
                    <span className="rounded bg-red-100 px-1.5 py-0.5 font-mono text-xs text-red-800">
                      {t.code}
                    </span>
                  )}
                </div>
                {t.message && <p className="mt-0.5 text-xs opacity-90">{t.message}</p>}
              </div>
              <button
                type="button"
                onClick={() => dismiss(t.id)}
                aria-label="Dismiss notification"
                className="rounded p-0.5 opacity-60 hover:opacity-100 focus:outline-none focus:ring-2 focus:ring-slate-400"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          ))}
        </div>
      </ToastContext.Provider>
    </QueryClientProvider>
  );
}
