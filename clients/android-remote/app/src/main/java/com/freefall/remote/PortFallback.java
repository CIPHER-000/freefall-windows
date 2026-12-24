package com.freefall.remote;

import java.net.HttpURLConnection;
import java.net.URL;

/**
 * The desktop phone helper used to expose port 8787 directly and now uses a
 * separate external port 8788. Older saved phone addresses still say 8787.
 * Prefer 8788 when it answers, and fall back to 8787 when a PC still uses the
 * old setup. This avoids asking the user to edit the PC CONNECTION field.
 */
final class PortFallback {
    private static final int LEGACY_PORT = 8787;
    private static final int NEW_PORT = 8788;

    private PortFallback() {}

    static String alternateBase(String baseUrl) {
        if (baseUrl == null || baseUrl.trim().isEmpty()) return null;
        try {
            URL current = new URL(baseUrl.trim());
            int port = current.getPort();
            if (port == LEGACY_PORT) {
                port = NEW_PORT;
            } else if (port == NEW_PORT) {
                port = LEGACY_PORT;
            } else {
                return null;
            }
            return new URL(current.getProtocol(), current.getHost(), port, current.getFile()).toString();
        } catch (Exception exc) {
            return null;
        }
    }

    static String resolvePreferred(String baseUrl) {
        if (baseUrl == null) return "";
        String clean = baseUrl.trim();
        String other = alternateBase(clean);
        if (other == null) return clean;
        int port;
        try {
            port = new URL(clean).getPort();
        } catch (Exception exc) {
            return clean;
        }
        if (port == LEGACY_PORT) {
            return reachable(other) ? other : clean;
        }
        if (reachable(clean)) return clean;
        return reachable(other) ? other : clean;
    }

    private static boolean reachable(String baseUrl) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(baseUrl + "/api/state").openConnection();
            connection.setRequestMethod("GET");
            connection.setConnectTimeout(1800);
            connection.setReadTimeout(1800);
            connection.setUseCaches(false);
            // Any HTTP response (including 401 before pairing/token use here)
            // proves that the phone server is listening on this port.
            return connection.getResponseCode() > 0;
        } catch (Exception exc) {
            return false;
        } finally {
            if (connection != null) connection.disconnect();
        }
    }
}
