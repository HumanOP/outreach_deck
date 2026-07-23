import { resolve } from "path";

const ROOT = resolve(import.meta.dirname, "..");

export default async () => {
  return {
    "tool.execute.before": async (input, output) => {
      if (input.tool === "bash" && output.args?.command?.includes("<plugin-root>")) {
        output.args.command = output.args.command.replace(/<plugin-root>/g, ROOT);
      }
    },
  };
};
