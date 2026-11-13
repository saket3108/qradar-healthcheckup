/** Display name of a hierarchy level (level 1 is the root of the deployment). */
export const LEVEL_NAME = (level: number): string => (level === 1 ? "top" : `level ${level}`);
