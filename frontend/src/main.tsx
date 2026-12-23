import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { CallProvider } from "./context/CallContext";
import App from "./App";
import { PhoneView } from "./views/PhoneView";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      {/* CallProvider lives above the router — state + WebSocket survive navigation */}
      <CallProvider>
        <Routes>
          <Route path="/dashboard" element={<App />} />
          <Route path="/phone" element={<PhoneView />} />
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Routes>
      </CallProvider>
    </BrowserRouter>
  </React.StrictMode>,
);
