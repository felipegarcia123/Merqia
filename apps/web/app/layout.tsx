import "@fontsource-variable/bricolage-grotesque/wght.css";
import "@fontsource-variable/atkinson-hyperlegible-next/wght.css";
import "./globals.css";
import { AppHeader } from "@/components/AppHeader";
import { ContextBar } from "@/components/ContextBar";
import { OperationalSessionProvider } from "@/components/OperationalSessionProvider";
import { PwaRegistrar } from "@/components/PwaRegistrar";

export const metadata = {
  title: "Merqia · Punto de venta",
  description: "El punto de venta que te dice qué comprar, cuánto y cuánto cuesta",
  applicationName: "Merqia",
  appleWebApp: { capable: true, title: "Merqia", statusBarStyle: "default" as const },
  icons: { icon: "/icons/icon-192.png", apple: "/icons/apple-touch-icon.png" },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="es"><body><OperationalSessionProvider><AppHeader /><ContextBar />{children}</OperationalSessionProvider><PwaRegistrar /></body></html>;
}
