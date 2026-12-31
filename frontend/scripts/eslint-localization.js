// The React literal rule covers visible children. This also guards text props.
export default {
  rules: {
    "translated-props": {
      meta: {
        type: "problem",
        schema: [],
        messages: {
          literal: "Move visible text into a locale catalog and call t().",
        },
      },
      create(context) {
        const visible = new Set([
          "aria-label",
          "placeholder",
          "title",
          "label",
          "note",
          "detail",
        ]);
        return {
          JSXAttribute(node) {
            if (!visible.has(node.name.name)) return;
            const inspect = (value) => {
              if (!value) return;
              if (
                value.type === "Literal" &&
                typeof value.value === "string" &&
                /[A-Za-zА-Яа-я]/.test(value.value)
              )
                context.report({ node: value, messageId: "literal" });
              else if (value.type === "JSXExpressionContainer")
                inspect(value.expression);
              else if (value.type === "ConditionalExpression") {
                inspect(value.consequent);
                inspect(value.alternate);
              } else if (value.type === "LogicalExpression") {
                inspect(value.left);
                inspect(value.right);
              }
            };
            inspect(node.value);
          },
        };
      },
    },
  },
};
