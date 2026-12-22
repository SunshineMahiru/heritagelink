import { request } from "./http";
import type {
  AuthUser,
  LoginRequest,
  RegisterRequest,
  TokenResponse,
  VerificationCodeRequest,
  VerificationCodeResponse,
} from "./types";

export const authApi = {
  sendVerificationCode(payload: VerificationCodeRequest): Promise<VerificationCodeResponse> {
    return request<VerificationCodeResponse>("/auth/verification-codes", {
      method: "POST",
      body: payload,
      auth: false,
    });
  },
  register(payload: RegisterRequest): Promise<TokenResponse> {
    return request<TokenResponse>("/auth/register", {
      method: "POST",
      body: payload,
      auth: false,
    });
  },
  login(payload: LoginRequest): Promise<TokenResponse> {
    return request<TokenResponse>("/auth/login", {
      method: "POST",
      body: payload,
      auth: false,
    });
  },
  refresh(): Promise<TokenResponse> {
    return request<TokenResponse>("/auth/refresh", {
      method: "POST",
      auth: false,
      skipAuthRefresh: true,
    });
  },
  logout(): Promise<void> {
    return request<void>("/auth/logout", { method: "POST", skipAuthRefresh: true });
  },
  logoutAll(): Promise<void> {
    return request<void>("/auth/logout-all", { method: "POST" });
  },
  me(): Promise<AuthUser> {
    return request<AuthUser>("/auth/me");
  },
};
