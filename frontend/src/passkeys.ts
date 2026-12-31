import { t } from "./i18n";
import { api } from "./api";
export const passkeySupported = () =>
  window.isSecureContext &&
  typeof PublicKeyCredential !== "undefined" &&
  Boolean(navigator.credentials);
export function decodeBase64(value: string): ArrayBuffer {
  const bytes = Uint8Array.from(
    atob(value.replace(/-/g, "+").replace(/_/g, "/")),
    (c) => c.charCodeAt(0),
  );
  return bytes.buffer;
}
export function encodeBase64(value: ArrayBuffer): string {
  return btoa(String.fromCharCode(...new Uint8Array(value)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}
function credentialJson(credential: PublicKeyCredential) {
  const response = credential.response;
  return {
    id: credential.id,
    rawId: encodeBase64(credential.rawId),
    type: credential.type,
    authenticatorAttachment: credential.authenticatorAttachment,
    clientExtensionResults: credential.getClientExtensionResults(),
    response:
      response instanceof AuthenticatorAttestationResponse
        ? {
            clientDataJSON: encodeBase64(response.clientDataJSON),
            attestationObject: encodeBase64(response.attestationObject),
            transports: response.getTransports(),
          }
        : {
            clientDataJSON: encodeBase64(response.clientDataJSON),
            authenticatorData: encodeBase64(
              (response as AuthenticatorAssertionResponse).authenticatorData,
            ),
            signature: encodeBase64(
              (response as AuthenticatorAssertionResponse).signature,
            ),
            userHandle: (response as AuthenticatorAssertionResponse).userHandle
              ? encodeBase64(
                  (response as AuthenticatorAssertionResponse).userHandle!,
                )
              : null,
          },
  };
}
export async function registerPasskey(label: string, password: string) {
  const { challenge_id, options } = await api<{
    challenge_id: string;
    options: Omit<
      PublicKeyCredentialCreationOptions,
      "challenge" | "user" | "excludeCredentials"
    > & {
      challenge: string;
      user: Omit<PublicKeyCredentialUserEntity, "id"> & { id: string };
      excludeCredentials?: {
        type: "public-key";
        id: string;
        transports?: AuthenticatorTransport[];
      }[];
    };
  }>("/account/passkeys/register/options", {
    label,
    current_password: password,
  });
  const publicKey = {
    ...options,
    challenge: decodeBase64(options.challenge),
    user: { ...options.user, id: decodeBase64(options.user.id) },
    excludeCredentials: options.excludeCredentials?.map((c) => ({
      ...c,
      id: decodeBase64(c.id),
    })),
  };
  const credential = (await navigator.credentials.create({
    publicKey,
  })) as PublicKeyCredential | null;
  if (!credential)
    throw new DOMException(
      t("passkeys.passkey_request_was_cancelled"),
      "NotAllowedError",
    );
  await api("/account/passkeys/register/verify", {
    challenge_id,
    credential: credentialJson(credential),
  });
}
export async function loginPasskey(username: string) {
  const { challenge_id, options } = await api<{
    challenge_id: string;
    options: Omit<
      PublicKeyCredentialRequestOptions,
      "challenge" | "allowCredentials"
    > & {
      challenge: string;
      allowCredentials?: {
        type: "public-key";
        id: string;
        transports?: AuthenticatorTransport[];
      }[];
    };
  }>("/auth/passkeys/options", { username });
  const credential = (await navigator.credentials.get({
    publicKey: {
      ...options,
      challenge: decodeBase64(options.challenge),
      allowCredentials: options.allowCredentials?.map((c) => ({
        ...c,
        id: decodeBase64(c.id),
      })),
    },
  })) as PublicKeyCredential | null;
  if (!credential)
    throw new DOMException(
      t("passkeys.passkey_request_was_cancelled"),
      "NotAllowedError",
    );
  await api("/auth/passkeys/verify", {
    challenge_id,
    credential: credentialJson(credential),
  });
}
