import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import App from "./App";
import { AuthProvider } from "./auth/AuthContext";
import { ToastProvider } from "./components/ui";
import { SiteProvider } from "./site/SiteContext";
import "@fontsource-variable/inter";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {/* a field whose value is in the address bar needs its new value in the same event: in a transition React first
        puts the old one back, and a date field then forgets the digit just typed (09:45 became 09:05) */}
    <BrowserRouter useTransitions={false}>
      <AuthProvider>
        {/* the site's own name, theme and colours: read once, for visitors too */}
        <SiteProvider>
          {/* above the router, so a toast survives the navigation that follows a save */}
          <ToastProvider>
            <App />
          </ToastProvider>
        </SiteProvider>
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);
