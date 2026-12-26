# Install or update Provingkit

This guide covers installing and updating Provingkit in Codex, Claude Code,
ChatGPT, and Claude.

## Download

Download the plugins you want from [Releases](https://github.com/nisavid/provingkit/releases).
Choose `provingkit-<plugin>-<version>.zip` for **Codex or ChatGPT**, or
`provingkit-<plugin>-<version>-claude.zip` for **Claude Code or Claude**.
The release page gives the plugin names and versions. GitHub's **Source code**
archives are for development.

The release page lists the plugins available in that release. For partial
installs, these common workflows need companions in the same format:

- **Tricritical reviews:** include Rolecasting.
- **Rolecasting's peer messages:** include Surreal Intercom.
- **Mergecraft PR publication:** include Tricritical and Rolecasting for review,
  plus Versionkeeping for commits and pushes.
- **Mergecraft repository setup** (`initializing-repositories`): include
  Versionkeeping, Artifact Customs for any third-party component, Tricritical
  and Rolecasting for any required independent review, and two plugins from
  outside Provingkit: [Impeccable](https://github.com/pbakaus/impeccable) and
  [Matt Pocock's skills](https://github.com/mattpocock/skills).
- **Artifact Customs:** add Rolecasting for delegation, Tricritical for review,
  Versionkeeping for Git, and Mergecraft for PRs, as your workflow needs.

## Codex CLI

Register the downloaded plugins in a local marketplace. This example installs
Rolecasting; add an entry for each plugin you want.

1. Create a `provingkit-release` folder. Inside it, extract the standard
   Rolecasting ZIP into `plugins/rolecasting`, so that
   `plugins/rolecasting/plugin.json` exists.
2. Create `provingkit-release/.agents/plugins/marketplace.json`:

   ```json
   {
     "name": "provingkit-release",
     "plugins": [
       {
         "name": "rolecasting",
         "source": {"source": "local", "path": "./plugins/rolecasting"},
         "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
         "category": "Productivity"
       }
     ]
   }
   ```

3. From the folder containing `provingkit-release`, run:

   ```sh
   codex plugin marketplace add ./provingkit-release
   codex plugin add rolecasting@provingkit-release
   ```

For additional plugins, extract each ZIP into its own `plugins/<name>` folder,
add its name and path to the catalog, and install it through `/plugins` or
`codex plugin add NAME@provingkit-release`, replacing `NAME` with the plugin's
name. Start a new session to use it.

To update a plugin, replace `NAME` with its name and follow these steps:

1. Remove the installed copy:

   ```sh
   codex plugin remove NAME@provingkit-release
   ```

2. In the registered `provingkit-release` folder, replace `plugins/NAME` with
   a fresh extraction of the new ZIP. Confirm that `plugins/NAME/plugin.json`
   exists.
3. Install the plugin from the updated marketplace folder and check its version:

   ```sh
   codex plugin add NAME@provingkit-release
   codex plugin list --marketplace provingkit-release --json
   ```

   Confirm that the installed version matches the release you downloaded, then
   start a new session.

See the [Codex plugin commands](https://learn.chatgpt.com/docs/cli/reference#codex-plugin)
and [local marketplace format](https://developers.openai.com/plugins/build/plugins#install-a-local-plugin-manually).

## Claude Code

To load a downloaded Claude ZIP for one session:

```sh
claude --plugin-dir ./plugin-claude.zip
```

Replace the example filename with your download. Repeat `--plugin-dir` for
each companion plugin. To update, start the next session with the new ZIPs.
To check a plugin's version, put the same flag before `plugin list`:

```sh
claude --plugin-dir ./plugin-claude.zip plugin list
```

For persistent installation, [upload the Claude ZIPs to your account](#claude-web-and-desktop).
In a terminal, Claude Code 2.1.273 or later syncs them when signed in with the
same Claude account. Each time it starts, it downloads new and updated plugins in
the background, and the download can finish after your session opens. Start
Claude Code, then run `claude plugin list` in another terminal. Once the list
shows the version you uploaded, run `/reload-plugins` in your session or start
another one. For a Desktop Code session,
[refresh Claude Desktop](#refresh-claude-desktop-after-an-update) instead.
Updates sync after you replace the account's uploaded ZIPs. API-key and
cloud-provider sessions do not use account sync.

If you signed in on an earlier version of Claude Code, that sign-in does not
cover account plugins until Claude Code renews it in the background. To get them
sooner, run `/login` again, then restart Claude Code.

See [session plugin flags](https://code.claude.com/docs/en/cli-reference#cli-flags),
[account sync](https://code.claude.com/docs/en/plugins/loading#synced-plugins),
and [`claude plugin list`](https://code.claude.com/docs/en/plugins/cli-reference#plugin-list).

## ChatGPT

In a managed workspace, you need [**Upload plugins** permission](https://learn.chatgpt.com/docs/enterprise/apps-and-connectors#choose-what-members-can-do-with-plugins).
If the upload action is unavailable, ask a workspace owner or administrator to
check that permission in **Permissions & roles**.

Upload the compressed ZIP through [ChatGPT on the web](https://chatgpt.com/):

| Action | Steps |
| --- | --- |
| **Install** | Open **Plugins**, select **Personal**, then choose **Add** and **Upload plugin archive**. Select the ZIP, then choose **Add plugin** and **Install plugin** when prompted. |
| **Update an uploaded ZIP** | Open the existing plugin, then choose **More actions**, **Upload new version**, and **Choose file**. Select the new ZIP. |

If the plugin is not in **Installed**, open its details and select **+** to
install it. After an update, check that its displayed version matches the release
you downloaded. Start a new chat in the web or **ChatGPT desktop app** and use
`@` to select a skill, or ask for it by name.

See [ChatGPT's plugin guide](https://learn.chatgpt.com/docs/plugins#use-and-install-plugins)
and [Plugins in ChatGPT](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt).

## Claude web and desktop

In [Claude on the web](https://claude.ai/) or the **Claude desktop app**:

1. Select **Plugins** in the sidebar. If the sidebar still shows **Customize**,
   select it, then **Plugins**. Choose **Add**, then **Upload plugin**.
2. Select the compressed Claude ZIP, then choose **Upload**. When updating, confirm
   **Replace** for the existing plugin and check that its displayed version
   matches the release you downloaded.
3. Enable the plugin. To find its skills, start a new chat and type `/`, or
   start a new Cowork task.

   If you updated a plugin used in a Desktop Code session,
   [check what the session loaded](#refresh-claude-desktop-after-an-update).

### Refresh Claude Desktop after an update

Run `/reload-plugins` in the affected Code session. Then ask Claude in that
session to load one of the plugin's skills without acting on it, and to report
which plugin folder the skill loaded from and the `version` in that folder's
`.claude-plugin/plugin.json`. Compare that version, or a changed file in that
folder, with the reviewed release. The **Plugins** screen and the CLI can show a
newer copy than Desktop loads.

- If the loaded copy matches the reviewed release, invoke a plugin skill that
  sends nothing and changes nothing. Continue only if it succeeds in the affected
  session. If the plugin has no such skill, record this session’s loaded identity
  as matched and its skill discovery as unverified. Independent rollout work may continue.
- If the check identifies the previous release before a restart, checkpoint
  active work. Fully quit Claude Desktop and reopen it. Return to the affected
  Code session. Verify that each peer route tied to the old connection reaches
  its intended recipient before sending anything on it. Run `/reload-plugins`
  again and repeat the check.
- For any other result, including a failed skill invocation, stop without
  restarting. Report the expected release, what you observed, and any reload
  or invocation error.

Send any report only on a route you have confirmed reaches the installation
owner, even if the route is new. If you cannot confirm a route, hold the report.

See [Claude's plugin guide](https://claude.com/docs/plugins/overview#find-and-add-a-plugin).

## If a skill is missing

Check that the plugin is installed or enabled, then try a new session.
In Claude Code, check `/plugin` for a same-named local or marketplace copy
that takes precedence over an account-synced plugin.
If the problem persists, [search existing reports](https://github.com/nisavid/provingkit/issues).
Add details to a matching report, or open a new one with the app, plugin,
version, and error message.

<details>
<summary>Optional: verify a download</summary>

The release page links a `.sha256` file for each ZIP. Download it into the same
folder as the ZIP, then run the check for your system in that folder. Replace
`plugin.zip` below with your downloaded filename.

**Linux**

```sh
sha256sum -c plugin.zip.sha256
```

**macOS**

```sh
shasum -a 256 -c plugin.zip.sha256
```

On Linux and macOS, a good ZIP prints `OK` and a changed one prints `FAILED`.

**Windows PowerShell**

```powershell
$expected = (Get-Content .\plugin.zip.sha256).Split()[0]
(Get-FileHash .\plugin.zip -Algorithm SHA256).Hash -eq $expected
```

A good ZIP prints `True` and a changed one prints `False`.

</details>
