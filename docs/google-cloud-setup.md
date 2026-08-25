# Google Cloud and rclone Setup

This guide configures a Google Drive rclone remote so `gdrive-md` can work with native Google Docs and, when granular patch support is used, call the Google Docs API with the same OAuth identity.

## Required components

The setup uses:

* A Google Cloud project controlled by the user or organization.
* The Google Drive API.
* The Google Docs API.
* An OAuth 2.0 desktop application client.
* An rclone Google Drive remote configured with that client.

Using a personally or organizationally controlled OAuth client avoids relying on rclone's shared client quota and lets the administrator enable the Google Docs API. See the [rclone Google Drive configuration guide](https://rclone.org/drive/) for current client-ID guidance.

## 1. Enable the APIs

In the [Google Cloud API Library](https://console.cloud.google.com/apis/library), select the intended project and enable:

1. **Google Drive API**
2. **Google Docs API**

API enablement and OAuth consent are separate. Adding an OAuth scope does not automatically enable its API.

## 2. Configure the OAuth consent screen

In **Google Auth Platform**, configure the application's branding, audience, and data access.

For an organization-controlled Google Workspace account, an internal application is normally the simplest option. An external application may require explicitly adding test users while it remains in testing status.

The workflow requires Google Drive access because rclone locates, exports, creates, and replaces Drive objects. Granular document updates additionally require a scope accepted by the Google Docs API.

Relevant scopes are:

```text
https://www.googleapis.com/auth/drive
https://www.googleapis.com/auth/documents
https://www.googleapis.com/auth/drive.metadata.readonly
```

`drive.metadata.readonly` is optional for this utility. The Google Docs [`documents.batchUpdate`](https://developers.google.com/workspace/docs/api/reference/rest/v1/documents/batchUpdate) method accepts `documents`, `drive`, or `drive.file`; a full `drive` token is therefore sufficient for both rclone Drive operations and Docs API updates.

Follow organizational policy and grant only the scopes appropriate for the account and documents being managed.

## 3. Create a desktop OAuth client

In the selected Google Cloud project:

1. Open **APIs & Services → Credentials**.
2. Create an **OAuth client ID**.
3. Select **Desktop app** as the application type.
4. Record the client ID and client secret securely.

Do not commit these values to a repository or place them in project documentation.

## 4. Configure rclone

Create or edit a Google Drive remote:

```bash
rclone config
```

Select the Google Drive backend and enter the custom OAuth client ID and client secret when prompted. Select a scope that permits the intended Drive operations; the standard `drive` scope supports the complete synchronization workflow.

If the remote already exists and its OAuth client or scopes changed, reconnect it:

```bash
rclone config reconnect my-drive:
```

Replace `my-drive` with the configured remote name. Complete the browser authorization flow using the Google account that should own or edit the documents.

## 5. Verify rclone access

Verify the remote without modifying Drive:

```bash
rclone about my-drive:
rclone lsf 'my-drive:Path/To/A/Folder' --max-depth 1
```

Then verify the utility:

```bash
gdrive-md doctor
gdrive-md -log debug list 'my-drive:Path/To/A/Folder'
```

## Token handling

Rclone stores OAuth credentials in its configuration file. Protect that file with operating-system permissions and optional rclone configuration encryption.

The Google Docs API proof of concept used this sequence:

1. Ask rclone to perform a read-only request so it refreshes an expired token.
2. Capture rclone's configuration inside the process.
3. Extract the access token in memory.
4. Send authenticated requests directly to `docs.googleapis.com`.

Tokens must never be printed, included in Rich DEBUG logs, written to temporary files, or passed as command-line arguments. Be aware that this command reveals decrypted configuration and should not be used casually:

```bash
rclone config dump
```

The utility's API integration must capture and parse its output internally without displaying it.

## Troubleshooting

### `403 PERMISSION_DENIED` and API disabled

Enable the Google Docs API in the same Cloud project that owns the OAuth client ID used by the rclone remote. The error normally identifies the project number.

### `401 UNAUTHENTICATED`

The cached access token may have expired. A normal rclone operation refreshes it:

```bash
rclone about my-drive:
```

If refreshing fails or the OAuth configuration changed, reconnect:

```bash
rclone config reconnect my-drive:
```

### API enabled but permission is still denied

Check all of the following:

* The Docs API was enabled in the OAuth client's project, not a different project.
* The authorized Google account can edit the target document.
* The OAuth token contains an accepted Docs API scope.
* An external consent-screen application includes the account as a test user when required.
* Workspace administrator API controls do not block the application or scopes.
