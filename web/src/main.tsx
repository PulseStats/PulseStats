import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import App from "./App";
import { AuthProvider } from "./auth/AuthContext";
import { ToastProvider } from "./components/ui";
import { SiteProvider } from "./site/SiteContext";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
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
