import { useEffect, useState } from "react";
import {
  getToken,
  setAuthToken,
  clearAuthToken,
  setUnauthorizedHandler,
} from "../services/apiClient";
import {
  getCurrentUserApi,
  loginApi,
  logoutApi,
} from "../services/authApi";


function getRoleFromToken(token: string | null): string {
  if (!token) return "parent";
  try {
    const payload = JSON.parse(atob(token.split(".")[1]));
    return payload.role || "parent";
  } catch {
    return "parent";
  }
}


export function useAuth() {
  const [isLoggedIn, setIsLoggedIn] = useState<boolean>(!!getToken());
  const [authNotice, setAuthNotice] = useState<string | null>(null);

  const [userRole, setUserRole] = useState<string>(
    getRoleFromToken(getToken()),
  );

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setAuthNotice("Your session expired. Please log in again.");
      setIsLoggedIn(false);
      setUserRole("parent");
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    const initialToken = getToken();
    if (!initialToken) return;
    let cancelled = false;
    getCurrentUserApi()
      .then((me) => {
        if (!cancelled && getToken() === initialToken) {
          setUserRole(me.role);
        }
      })
      .catch(() => {
        // Matching-token 401 is handled by apiClient.requestJson.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const login = async (email: string, password: string) => {
    const response = await loginApi(email, password);
    setAuthNotice(null);
    setAuthToken(response.access_token);
    setIsLoggedIn(true);

    setUserRole(getRoleFromToken(response.access_token));
  };

  const logout = () => {
    const token = getToken();
    setAuthNotice(null);
    clearAuthToken();
    setIsLoggedIn(false);
    setUserRole("parent");
    if (token) {
      void logoutApi(token).catch(() => {});
    }
  };

  return {
    isLoggedIn,
    userRole,
    authNotice,
    login,
    logout,
  };
}
