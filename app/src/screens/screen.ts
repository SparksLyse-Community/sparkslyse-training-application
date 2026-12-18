export interface Screen {
  /** Appelé à chaque changement de l'état */
  update(): void;
  destroy(): void;
}
