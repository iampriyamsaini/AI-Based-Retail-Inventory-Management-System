
import React, {
    createContext,
    useContext,
    useEffect,
    useState
} from 'react';

import { authService, onSessionExpired } from '../services/api';
import { authStorage } from '../services/authStorage';

const AuthContext = createContext(null);

// The message shown on the login screen after a session genuinely ends.
export const SESSION_EXPIRED_MESSAGE =
    'Your session expired. Please log in again.';

export const AuthProvider = ({ children }) => {
    const [user, setUser] = useState(null);
    const [authLoading, setAuthLoading] = useState(true);

    // Restore existing login session
    useEffect(() => {
        let isMounted = true;

        const restoreSession = async () => {
            const token = authStorage.getToken();

            if (!token) {
                if (isMounted) setAuthLoading(false);
                return;
            }

            try {
                // If the access token has expired, the API interceptor renews
                // it transparently using the refresh token before resolving.
                const response = await authService.getMe();

                if (isMounted) {
                    setUser(response.data);
                }

                authStorage.setProfile(response.data);
            } catch (error) {
                const status = error?.response?.status;

                if (status === 401 || status === 403) {
                    // Definitively invalid / revoked: end the session.
                    authStorage.clearAll();
                    authStorage.setNotice(SESSION_EXPIRED_MESSAGE);

                    if (isMounted) setUser(null);
                } else {
                    // Transient failure (network blip, timeout, server restart):
                    // keep the stored session and fall back to the cached
                    // profile instead of forcing the user to log in again.
                    const cachedProfile = authStorage.getProfile();

                    if (isMounted) {
                        setUser(cachedProfile || null);
                    }
                }
            } finally {
                if (isMounted) {
                    setAuthLoading(false);
                }
            }
        };

        restoreSession();

        return () => {
            isMounted = false;
        };
    }, []);

    // React to a session ending mid-use (expired and un-renewable, or revoked).
    useEffect(() => {
        const unsubscribe = onSessionExpired(() => {
            authStorage.clearAll();
            authStorage.setNotice(SESSION_EXPIRED_MESSAGE);
            setUser(null);
        });

        return unsubscribe;
    }, []);

    // Login
    const login = async (credentials) => {
        const response = await authService.login(credentials);

        authStorage.setToken(response.data.access_token);

        if (response.data.refresh_token) {
            authStorage.setRefreshToken(response.data.refresh_token);
        }

        // Fetch the full profile (phone, designation, avatar, etc.)
        try {
            const profile = await authService.getMe();
            setUser(profile.data);
            authStorage.setProfile(profile.data);
        } catch (error) {
            setUser(response.data.user);
            authStorage.setProfile(response.data.user);
        }

        return response.data;
    };

    // Registration
    const register = async (userData) => {
        const response = await authService.register(userData);
        return response.data;
    };

    // Email verification
    const verifyEmail = async (data) => {
        const response = await authService.verifyEmail(data);
        return response.data;
    };

    // Resend OTP
    const resendOTP = async (data) => {
        const response = await authService.resendOTP(data);
        return response.data;
    };

    // Forgot-password flow (public). Each step returns the raw backend data so
    // the recovery page can react to the (deliberately generic) responses.
    const forgotPassword = async (email) => {
        const response = await authService.forgotPassword(email);
        return response.data;
    };

    const verifyResetOTP = async (email, otp) => {
        const response = await authService.verifyResetOTP(email, otp);
        return response.data;
    };

    const resendResetOTP = async (email) => {
        const response = await authService.resendResetOTP(email);
        return response.data;
    };

    const resetPassword = async (payload) => {
        const response = await authService.resetPassword(payload);
        return response.data;
    };

    // Authenticated change password. The backend revokes every session
    // (including this one), so the caller clears the local session afterwards.
    const changePassword = async (payload) => {
        const response = await authService.changePassword(payload);
        return response.data;
    };

    // Drop the local session without a server round-trip. Used after the
    // backend has already invalidated every session (password change).
    const clearSession = () => {
        authStorage.clearAll();
        setUser(null);
    };

    // Logout: revoke the refresh session server-side, then clear locally.
    const logout = () => {
        const refreshToken = authStorage.getRefreshToken();

        if (refreshToken) {
            // Best-effort server-side revocation; never block the UI on it.
            authService.logout(refreshToken).catch(() => {});
        }

        authStorage.clearAll();
        setUser(null);
    };

    // Reload the authenticated user's profile from the backend
    const refreshUser = async () => {
        const response = await authService.getMe();
        setUser(response.data);
        authStorage.setProfile(response.data);
        return response.data;
    };

    // Persist profile changes and update local state
    const updateProfile = async (profile) => {
        const response = await authService.updateProfile(profile);
        setUser(response.data);
        authStorage.setProfile(response.data);
        return response.data;
    };

    // Persist the individual UI theme preference against the authenticated
    // user's own account. The backend derives the account from the bearer
    // token, so this can only ever change the calling user's preference -- it
    // can never modify another user's (or the business's) setting.
    const updateTheme = async (theme) => {
        const response = await authService.updateProfile({ theme });
        setUser(response.data);
        authStorage.setProfile(response.data);
        return response.data;
    };

    const value = {
        user,
        authLoading,
        isAuthenticated: !!user,
        login,
        register,
        verifyEmail,
        resendOTP,
        forgotPassword,
        verifyResetOTP,
        resendResetOTP,
        resetPassword,
        changePassword,
        clearSession,
        logout,
        refreshUser,
        updateProfile,
        updateTheme
    };

    return (
        <AuthContext.Provider value={value}>
            {children}
        </AuthContext.Provider>
    );
};

export const useAuth = () => {
    const context = useContext(AuthContext);

    if (!context) {
        throw new Error('useAuth must be used within AuthProvider');
    }

    return context;
};
