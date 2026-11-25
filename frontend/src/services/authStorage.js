
const TOKEN_KEY = 'stockify_access_token';

export const authStorage = {
  getToken: () => sessionStorage.getItem(TOKEN_KEY),

  setToken: (token) => {
    sessionStorage.setItem(TOKEN_KEY, token);
  },

  clearToken: () => {
    sessionStorage.removeItem(TOKEN_KEY);
  }
};
