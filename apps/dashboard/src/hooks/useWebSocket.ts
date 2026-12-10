import { useEffect, useState } from 'react';
import type { WSMessage } from '../types';

function resolveSocketUrl(url: string): string {
  if (url.startsWith('ws://') || url.startsWith('wss://')) return url;
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const path = url.startsWith('/') ? url : `/${url}`;
  return `${proto}//${window.location.host}${path}`;
}

export function useWebSocket(url: string, token: string | null) {
  const [isConnected, setIsConnected] = useState(false);
  const [inbox, setInbox] = useState<WSMessage[]>([]);

  useEffect(() => {
    setIsConnected(false);
    setInbox([]);
    if (!token) return;
    let disposed = false;
    let reconnectTimer: number | undefined;
    let socket: WebSocket | null = null;

    const connect = () => {
      if (disposed) return;
      if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
        return;
      }
      const next = new WebSocket(resolveSocketUrl(url));
      socket = next;

      next.onopen = () => {
        if (disposed || socket !== next) return;
        next.send(token);
        setIsConnected(true);
      };

      next.onmessage = (event) => {
        if (disposed || socket !== next) return;
        try {
          const parsed: WSMessage = JSON.parse(event.data);
          setInbox((prev) => {
            const base = prev.length >= 4000 ? prev.slice(prev.length - 3000) : prev;
            return [...base, parsed];
          });
        } catch (err) {
          console.error('Failed to parse WebSocket message:', err);
        }
      };

      next.onclose = (event) => {
        if (socket !== next) return;
        socket = null;
        if (!disposed) {
          setIsConnected(false);
          if (event.code !== 1008) reconnectTimer = window.setTimeout(connect, 2000);
        }
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimer !== undefined) {
        window.clearTimeout(reconnectTimer);
      }
      const current = socket;
      socket = null;
      if (current) {
        current.onopen = null;
        current.onmessage = null;
        current.onclose = null;
        current.close();
      }
    };
  }, [url, token]);

  return { isConnected, lastMessage: inbox[inbox.length - 1] ?? null, inbox };
}
