import { request } from "./http";
import type {
  AuthUser,
  LoginRequest,
  RegisterRequest,
  TokenResponse,
  VerificationCodeRequest,
  VerificationCodeResponse,
} from "./types";

export interface InheritorProfile {
  real_name: string;
  craft_types: Array<"ceramic" | "embroidery">;
  sub_types: string[];
  region: string | null;
  studio_name: string | null;
  years_exp: number | null;
  bio: string | null;
  awards: string[];
  cert_status: "unverified" | "pending" | "verified";
  is_certified: boolean;
  cert_level: string | null;
}

export interface BuyerProfile {
  buyer_type: "brand" | "platform" | "collector" | "designer" | "other";
  interested_crafts: Array<"ceramic" | "embroidery">;
  company_name: string | null;
  budget_range: string | null;
  bio: string | null;
}

export interface MeResponse {
  user: AuthUser;
  inheritor_profile: InheritorProfile | null;
  buyer_profile: BuyerProfile | null;
}

export interface UserProfileUpdatePayload {
  real_name?: string | null;
  region?: string | null;
  studio_name?: string | null;
  company_name?: string | null;
  bio?: string | null;
}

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
  me(): Promise<MeResponse> {
    return request<MeResponse>("/auth/me");
  },
  updateMe(payload: UserProfileUpdatePayload): Promise<MeResponse> {
    return request<MeResponse>("/auth/me", { method: "PATCH", body: payload });
  },
};
