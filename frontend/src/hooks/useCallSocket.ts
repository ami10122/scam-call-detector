import { useEffect, useRef, useCallback } from "react";
import type { WsEvent } from "../types";

export function useCallSocket(
  callId: string | null,
  onEvent: (event: WsEvent) => void,
) {
  const wsRef = useRef<WebSocket | null>(null);
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  useEffect(() => {
    if (!callId) return;

    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${protocol}://${window.location.host}/ws/${callId}`);
    wsRef.current = ws;

    ws.onmessage = (e) => {
      try {
        const event: WsEvent = JSON.parse(e.data);
        onEventRef.current(event);
      } catch {
        // ignore malformed frames
      }
    };

    ws.onerror = () => {
      console.error("WebSocket error");
    };

    return () => {
      ws.close();
    };
  }, [callId]);

  const send = useCallback((data: unknown) => {
    wsRef.current?.send(JSON.stringify(data));
  }, []);

  return { send };
}
