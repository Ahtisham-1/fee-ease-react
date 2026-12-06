import { useEffect, useState } from "react";
import {
  ApiError,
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


  const [userRole, setUserRole] = useState<string>(
    getRoleFromToken(getToken()),
  );

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setIsLoggedIn(false);
      setUserRole("parent");
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    const token = getToken();
    if (!token) return;
    let cancelled = false;
    getCurrentUserApi()
      .then((me) => {
        if (!cancelled) {
          setUserRole(me.role);
        }
      })
      .catch((error) => {
        if (cancelled) return;
        if (error instanceof ApiError && error.status === 401) {
          clearAuthToken();
          setIsLoggedIn(false);
          setUserRole("parent");
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const login = async (email: string, password: string) => {
    const response = await loginApi(email, password);
    setAuthToken(response.access_token);
    setIsLoggedIn(true);

    setUserRole(getRoleFromToken(response.access_token));
  };

  const logout = () => {
    const token = getToken();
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
    login,
    logout,
  };
}
