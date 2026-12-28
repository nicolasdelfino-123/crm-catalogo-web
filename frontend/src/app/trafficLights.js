export const TRAFFIC_LIGHT_COLORS = ["red", "purple", "yellow", "green", "lilac"];

export function trafficLightLabel(color) {
  return { red: "Rojo", yellow: "Amarillo", green: "Verde", lilac: "Lila · Excelente", purple: "Morado · Baja directa" }[color] || "Rojo";
}
