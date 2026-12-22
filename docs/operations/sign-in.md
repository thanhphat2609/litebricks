# Sign-in with Google

Google checks who the person is; you decide who may come in. Do this once per server.

## 1. Create the client at Google

In the [Google Cloud console](https://console.cloud.google.com/auth/clients), in any project:

1. Fill in the consent screen: a name and your email address.
2. Create a client of the type **Web application**.
3. Under **Authorized redirect URIs** add the address of your server plus `/api/2.0/auth/google/callback`, for example
   `https://lakehouse.example.com/api/2.0/auth/google/callback` or `http://localhost:8000/api/2.0/auth/google/callback`.
4. Copy the client ID and the client secret.

## 2. Settings

| Variable | Value |
|---|---|
| `LITEBRICKS_AUTH_MODE` | `google` |
| `LITEBRICKS_PUBLIC_URL` | the address people type, for example `https://lakehouse.example.com`; `http://` only for localhost |
| `LITEBRICKS_ADMIN_EMAIL` | your own address: this person is the admin |
| `LITEBRICKS_ALLOWED_EMAILS` | who else may sign in, separated by commas |
| `LITEBRICKS_ALLOWED_EMAIL_DOMAINS` | or a whole company, for example `example.com`. **`gmail.com` here lets everybody with a Gmail address in** |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | from step 1 |

The server does not start when one of them is missing. Also set `LITEBRICKS_SANDBOX=docker` (the non-prod stack does this already):
without it, one person's Python cells can read another person's files.

With the [deploy from GitHub](../infrastructure/deploy.md) you only fill in the client ID, the secret and the email addresses there. Until then the server uses the admin token.

## What happens

The first time, a person is asked "What should we call you?" and gets their code folder and database. A session lasts 12 hours.
To shut a person out, remove the address and restart; also delete their tokens (**Admin**), because tokens keep working until they end.

**Not tested yet:** a sign-in with a real Google client. The tests use a stand-in for Google.
