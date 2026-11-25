
import React, {
    createContext,
    useContext,
    useEffect,
    useState
} from 'react';

import { authService } from '../services/api';
import { authStorage } from '../services/authStorage';

const AuthContext = createContext(null);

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
                const response = await authService.getMe();

                if (isMounted) {
                    setUser(response.data);
                }
            } catch (error) {
                authStorage.clearToken();

                if (isMounted) {
                    setUser(null);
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

    // Login
    const login = async (credentials) => {
        const response = await authService.login(credentials);

        authStorage.setToken(response.data.access_token);
        setUser(response.data.user);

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

    // Logout
    const logout = () => {
        authStorage.clearToken();
        setUser(null);
    };

    const value = {
        user,
        authLoading,
        isAuthenticated: !!user,
        login,
        register,
        verifyEmail,
        resendOTP,
        logout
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
