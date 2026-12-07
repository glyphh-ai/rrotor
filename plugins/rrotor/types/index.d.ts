/** A rrotor's address and where it came from: RROTOR_URL, or the path of the file the installer wrote. */
export type RrotorAddress = { url: string; from: string }

/** The rrotor as last looked at: no address set, a value that is not an address, not answering, answering but
 *  not taking the call (a wrong token, or none to send), or up with its version. */
export type RrotorStatus =
  | { state: 'unset' }
  | { state: 'bad'; why: string }
  | { state: 'down'; url: string; from: string }
  | { state: 'refused'; url: string; from: string; why: string }
  | { state: 'up'; url: string; from: string; version: string }

/** The panel's last word: what a command did or why not, and a page to open. */
export type GlyphhNote = { text: string; isError: boolean; link?: string }

declare module 'claude-code' {
  interface PluginState {
    rrotor: {
      /** The person's rrotor as /rrotor or Refresh last found it; null before either. */
      rrotor: RrotorStatus | null
      note: GlyphhNote | null
    }
  }
}
