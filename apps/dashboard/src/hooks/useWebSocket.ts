import { useEffect, useRef, useState } from 'react';
import type { WSMessage } from '../types';

export function useWebSocket(url: string) {
  const [isConnected, setIsConnected] = useState(false);
  const [lastMessage, setLastMessage] = useState<WSMessage | null>(null);
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let shouldReconnect = true;
    let reconnectTimer: number | undefined;

    const connect = () => {
      const socket = new WebSocket(url);
      wsRef.current = socket;

      socket.onopen = () => setIsConnected(true);

      socket.onclose = () => {
        setIsConnected(false);
        if (shouldReconnect) {
          reconnectTimer = window.setTimeout(connect, 2000);
        }
      };

      socket.onmessage = (event) => {
        try {
          const parsed: WSMessage = JSON.parse(event.data);
          setLastMessage(parsed);
        } catch (err) {
          console.error('Failed to parse WebSocket message:', err);
        }
      };
    };

    connect();

    return () => {
      shouldReconnect = false;
      if (reconnectTimer !== undefined) {
        window.clearTimeout(reconnectTimer);
      }
      wsRef.current?.close();
    };
  }, [url]);

  return { isConnected, lastMessage };
}
