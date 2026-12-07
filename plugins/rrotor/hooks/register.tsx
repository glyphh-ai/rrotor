import type { Register } from 'claude-code'

import { registerRrotor } from './rrotor/index'

export const register: Register = on => {
  registerRrotor(on)
}
