import { createContext } from 'react'

/** Explicit host capability: goal pause is a manual operation, not loop activation. */
export const ManualGoalPauseContext = createContext(false)
