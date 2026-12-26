    // NODE-UI-START
    function nodeSetInfo(node, text, isError) {
      if (!node || !node.widgets) return;
      const widget = node.widgets.find((item) => item.__infoWidget);
      if (!widget) return;
      widget.value = String(text || "");
      widget.__error = !!isError;
      nodeRedraw();
    }

    function nodeRefreshInfo(node) {
      if (!node || node.type !== "dmx.select" || !nodeUi.editor) return;
      if (!nodeUi.graph || !(nodeUi.graph._nodes || []).includes(node)) return;
      const widget = (node.widgets || []).find((item) => item.__infoWidget);
      if (!widget) return;
      if (!liveConnected) {
        nodeSetInfo(node, "Connect to verify selection", false);
        return;
      }
      const seq = (node.__infoSeq || 0) + 1;
      node.__infoSeq = seq;
      nodeRequestPreview(nodePreviewPayload(node)).then((result) => {
        if (node.__infoSeq !== seq) return;
        if (!nodeUi.graph || !(nodeUi.graph._nodes || []).includes(node)) return;
        if (result.ok) nodeSetInfo(node, result.summary, false);
        else nodeSetInfo(node, nodePreviewErrorMessage(result), true);
      });
    }

    function nodeScheduleInfoRefresh(node, delay) {
      if (!node || node.type !== "dmx.select") return;
      if (node.__infoTimer) clearTimeout(node.__infoTimer);
      node.__infoTimer = setTimeout(() => {
        node.__infoTimer = null;
        nodeRefreshInfo(node);
      }, delay === undefined ? 200 : delay);
    }

    function nodeRefreshAllInfo() {
      if (!nodeUi.graph) return;
      let index = 0;
      for (const node of nodeUi.graph._nodes || []) {
        if (node.type !== "dmx.select") continue;
        nodeScheduleInfoRefresh(node, 200 + index * 60);
        index += 1;
      }
    }

    function nodeCommitExpr(node, key, widget, text) {
      if (!node || !widget) return;
      widget.__draft = String(text);
      widget.__draftError = null;
      widget.__draftPending = true;
      nodeSetInfo(node, "Checking selection...", false);
      nodeRedraw();
      const seq = (widget.__previewSeq || 0) + 1;
      widget.__previewSeq = seq;
      nodeRequestPreview(nodePreviewPayload(node)).then((result) => {
        if (widget.__previewSeq !== seq) return;
        widget.__draftPending = false;
        if (!nodeUi.graph || !(nodeUi.graph._nodes || []).includes(node)) return;
        if (result.ok) {
          widget.__draft = null;
          widget.__draftError = null;
          nodeSetParam(node, key, String(text));
          nodeSetInfo(node, result.summary, false);
        } else {
          const message = nodePreviewErrorMessage(result);
          widget.__draftError = message;
          nodeSetInfo(node, message, true);
          showNodeToast(message, true);
        }
        nodeRedraw();
      });
    }

    function nodeOpenExprEditor(node, key, widget, event) {
      if (!nodeUi.canvas || !widget) return;
      const params = node.properties.params || {};
      const current = widget.__draft !== null && widget.__draft !== undefined
        ? String(widget.__draft)
        : String(params[key] === undefined ? "" : params[key]);
      const dialog = nodeUi.canvas.prompt(
        nodeHumanLabel(key),
        current,
        (value) => nodeCommitExpr(node, key, widget, value),
        event,
        false
      );
      if (!dialog) return;
      const input = dialog.querySelector("input.value");
      if (!input) return;
      const check = document.createElement("div");
      check.className = "node-dialog-check";
      check.textContent = "Enter to verify and save";
      dialog.appendChild(check);
      let liveSeq = 0;
      let liveTimer = null;
      input.addEventListener("input", () => {
        if (liveTimer) clearTimeout(liveTimer);
        const seq = ++liveSeq;
        liveTimer = setTimeout(() => {
          liveTimer = null;
          const payload = nodePreviewPayload(node);
          if (key === "universe") payload.universe = input.value;
          else payload.channel = input.value;
          nodeRequestPreview(payload).then((result) => {
            if (seq !== liveSeq || !dialog.parentNode) return;
            const text = result.ok ? result.summary : nodePreviewErrorMessage(result);
            check.textContent = text;
            check.className = `node-dialog-check${result.ok ? "" : " is-error"}`;
          });
        }, 200);
      });
    }

    function nodeAddWidgets(node, entry) {
      for (const param of entry.params || []) {
        const key = param.key;
        const descriptor = { key, kind: param.kind, min: param.min, max: param.max, options: param.options, default: param.default };
        const label = entry.type === "output.light" && key === "target"
          ? "Group"
          : nodeHumanLabel(key);
        let widget = null;
        if (param.kind === "bool") {
          widget = node.addWidget("toggle", label, !!node.properties.params[key],
            (value) => nodeSetParam(node, key, value), { on: "On", off: "Off" });
        } else if (param.kind === "enum") {
          widget = node.addWidget("combo", label, node.properties.params[key],
            (value) => nodeSetParam(node, key, value), { values: (param.options || []).slice() });
        } else if (param.kind === "int" || param.kind === "float") {
          if (entry.type === "input.value" && key === "value") {
            widget = node.addCustomWidget({
              name: label, type: "ui_value", value: Number(node.properties.params[key]) || 0,
              computeSize: (width) => [width, NODE_STYLE.widgetHeight],
              draw: (ctx, n, width, y, height) => nodeDrawValueWidget(ctx, n, width, y, height, widget),
              mouse: (event, pos, n) => nodeValueWidgetMouse(event, pos, n, widget)
            });
            widget.__valueWidget = true;
          } else {
            const options = { step: param.kind === "int" ? 1 : 0.01, precision: param.kind === "int" ? 0 : 3 };
            if (param.min !== null && param.min !== undefined) options.min = Number(param.min);
            if (param.max !== null && param.max !== undefined) options.max = Number(param.max);
            widget = node.addWidget("number", label, Number(node.properties.params[key]) || 0,
              (value) => nodeSetParam(node, key, value), options);
          }
        } else if (param.kind === "expr") {
          widget = node.addCustomWidget({
            name: label, type: "ui_expr", value: String(node.properties.params[key] ?? ""),
            computeSize: (width) => [width, NODE_STYLE.widgetHeight],
            draw: (ctx, n, width, y, height) => nodeDrawExprWidget(ctx, n, width, y, height, widget, key),
            mouse: (event, pos, n) => nodeExprWidgetMouse(event, pos, n, key, widget)
          });
          widget.__exprWidget = true;
          widget.__draft = null;
          widget.__draftError = null;
        } else if (param.kind === "color") {
          widget = node.addCustomWidget({
            name: label, type: "ui_color", value: node.properties.params[key],
            computeSize: (width) => [width, NODE_STYLE.colorWidgetHeight],
            draw: (ctx, n, width, y) => nodeDrawColorWidget(ctx, n, width, y, key, label),
            mouse: (event, pos, n) => nodeColorWidgetMouse(event, pos, n, key)
          });
        } else if (param.kind === "ramp") {
          widget = node.addCustomWidget({
            name: label, type: "ui_ramp", value: node.properties.params[key],
            computeSize: (width) => [width, NODE_STYLE.rampWidgetHeight],
            draw: (ctx, n, width, y, height) => nodeDrawRampWidget(ctx, n, width, y, height, widget),
            mouse: (event, pos, n) => nodeRampWidgetMouse(event, pos, n, widget)
          });
          widget.__rampWidget = true;
        }
        if (widget) widget.__paramKey = key;
        void descriptor;
      }
      for (const input of entry.inputs || []) {
        if (!input.widget) continue;
        const key = input.key;
        const options = { step: 0.01, precision: 3 };
        if (input.min !== null && input.min !== undefined) options.min = Number(input.min);
        if (input.max !== null && input.max !== undefined) options.max = Number(input.max);
        const widget = node.addWidget("number", input.name || key, Number(node.properties.params[key]) || 0,
          (value) => nodeSetParam(node, key, value), options);
        widget.__paramKey = key;
      }
      if (entry.type === "input.button") {
        const widget = node.addCustomWidget({
          name: "Hold button", type: "ui_button", value: 0,
          computeSize: (width) => [width, NODE_STYLE.buttonWidgetHeight],
          draw: (ctx, n, width, y, height) => nodeDrawButtonWidget(ctx, n, width, y, height),
          mouse: (event, pos, n) => nodeButtonWidgetMouse(event, pos, n)
        });
        widget.__buttonWidget = true;
        if ((node.properties.params.mode || "hold") === "toggle") widget.name = "Toggle button";
      }
      if (entry.type === "dmx.select") {
        const widget = node.addCustomWidget({
          name: "Selection", type: "ui_info", value: "…",
          computeSize: (width) => [width, NODE_STYLE.infoWidgetHeight],
          draw: (ctx, n, width, y) => nodeDrawInfoWidget(ctx, n, width, y, widget)
        });
        widget.__infoWidget = true;
        widget.__error = false;
      }
      node.setSize(node.computeSize());
    }

    function nodeDrawColorWidget(ctx, node, width, y, key, label) {
      const rgb = node.properties.params[key] || [1, 1, 1];
      const margin = NODE_STYLE.fieldMargin;
      const barY = y + NODE_STYLE.fieldInsetY;
      const barH = NODE_STYLE.colorBarHeight;
      ctx.save();
      nodeFieldShape(ctx, margin, barY, width - margin * 2, barH);
      ctx.fillStyle = NODE_STYLE.field;
      ctx.fill();
      ctx.strokeStyle = NODE_STYLE.bodyOutline;
      ctx.lineWidth = NODE_STYLE.outlineWidth;
      ctx.stroke();
      ctx.beginPath();
      ctx.roundRect(margin + 1, barY + 1, width - margin * 2 - 2, barH - 2,
        [Math.max(1, NODE_STYLE.fieldRadius - 1)]);
      ctx.fillStyle = nodeRgbToCss(rgb, 1);
      ctx.fill();
      ctx.strokeStyle = NODE_STYLE.socketOutline;
      ctx.stroke();
      ctx.fillStyle = NODE_STYLE.fieldText;
      ctx.font = `${NODE_STYLE.textSize}px Arial`;
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      ctx.fillText(label, margin + NODE_STYLE.fieldPadding, barY + barH * 0.5);
      ctx.textAlign = "right";
      ctx.fillStyle = NODE_STYLE.bodyOutline;
      ctx.fillText(nodeRgbToHex(rgb), width - margin - NODE_STYLE.fieldPadding, barY + barH * 0.5);
      ctx.restore();
    }

    function nodeColorWidgetMouse(event, pos, node, key) {
      if (event.type !== NODE_POINTER + "down" || event.button === 2) return false;
      nodeOpenColorPicker(node.properties.params[key] || [0, 0, 0], (rgb) => {
        node.properties.params[key] = rgb.slice(0, 3);
        nodeQueueParam(node, key, rgb);
      });
      return true;
    }

    function nodeFitCanvasText(ctx, text, maxWidth) {
      const value = String(text);
      if (ctx.measureText(value).width <= maxWidth) return value;
      let low = 0;
      let high = value.length;
      while (low < high) {
        const middle = Math.ceil((low + high) / 2);
        if (ctx.measureText(`${value.slice(0, middle)}…`).width <= maxWidth) low = middle;
        else high = middle - 1;
      }
      return `${value.slice(0, low)}…`;
    }

    function nodeWrapCanvasText(ctx, text, maxWidth, maxLines) {
      const words = String(text || "").split(/\s+/);
      const lines = [];
      let line = "";
      for (const word of words) {
        const candidate = line ? `${line} ${word}` : word;
        if (ctx.measureText(candidate).width <= maxWidth || !line) {
          line = candidate;
        } else {
          lines.push(line);
          line = word;
        }
        if (lines.length >= maxLines) break;
      }
      if (line && lines.length < maxLines) lines.push(line);
      if (lines.length === maxLines) {
        const rest = lines[maxLines - 1];
        if (ctx.measureText(rest).width > maxWidth) {
          lines[maxLines - 1] = nodeFitCanvasText(ctx, rest, maxWidth);
        }
      }
      return lines;
    }

    function nodeDrawExprWidget(ctx, node, width, y, height, widget, key) {
      const params = node.properties.params || {};
      const draft = widget.__draft;
      const shown = draft !== null && draft !== undefined
        ? String(draft)
        : String(params[key] === undefined ? "" : params[key]);
      const failed = !!widget.__draftError;
      const margin = NODE_STYLE.fieldMargin;
      const padding = NODE_STYLE.fieldPadding;
      const fieldWidth = Math.max(1, width - margin * 2);
      const fieldHeight = Math.max(18, height || NODE_STYLE.widgetHeight);
      ctx.save();
      nodeFieldShape(ctx, margin, y, fieldWidth, fieldHeight);
      ctx.fillStyle = widget.__draftPending ? NODE_STYLE.fieldActive : NODE_STYLE.field;
      ctx.fill();
      ctx.lineWidth = failed ? NODE_STYLE.checkboxWidth : NODE_STYLE.outlineWidth;
      ctx.strokeStyle = failed ? NODE_STYLE.errorText : NODE_STYLE.bodyOutline;
      ctx.stroke();
      const scale = nodeUi.canvas ? nodeUi.canvas.ds.scale : 1;
      if (scale > 0.5) {
        ctx.font = `${NODE_STYLE.textSize}px Arial`;
        ctx.textBaseline = "middle";
        ctx.textAlign = "left";
        ctx.fillStyle = NODE_STYLE.fieldLabel;
        const label = widget.name || nodeHumanLabel(key);
        ctx.fillText(label, margin + padding, y + fieldHeight * 0.5);
        const labelWidth = ctx.measureText(label).width;
        const textWidth = Math.max(1, fieldWidth - padding * 3 - labelWidth);
        ctx.textAlign = "right";
        ctx.fillStyle = failed ? NODE_STYLE.errorText : NODE_STYLE.fieldText;
        ctx.fillText(
          nodeFitCanvasText(ctx, shown || "—", textWidth),
          margin + fieldWidth - padding,
          y + fieldHeight * 0.5
        );
      }
      ctx.restore();
    }

    function nodeExprWidgetMouse(event, pos, node, key, widget) {
      void pos;
      if (event.type !== NODE_POINTER + "down" || event.button === 2) return false;
      nodeOpenExprEditor(node, key, widget, event);
      return true;
    }

    // ---- Value node field (input.value) ----
    function nodeDrawValueWidget(ctx, node, width, y, height, widget) {
      const margin = NODE_STYLE.fieldMargin;
      const fieldHeight = Math.max(18, height || NODE_STYLE.widgetHeight);
      ctx.save();
      nodeFieldShape(ctx, margin, y, width - margin * 2, fieldHeight);
      ctx.fillStyle = widget.__valueDrag ? NODE_STYLE.fieldActive : NODE_STYLE.field;
      ctx.fill();
      ctx.lineWidth = NODE_STYLE.outlineWidth;
      ctx.strokeStyle = NODE_STYLE.bodyOutline;
      ctx.stroke();
      const scale = nodeUi.canvas ? nodeUi.canvas.ds.scale : 1;
      if (scale > 0.5) {
        ctx.font = `${NODE_STYLE.textSize}px Arial`;
        ctx.textBaseline = "middle";
        ctx.textAlign = "center";
        ctx.fillStyle = NODE_STYLE.fieldText;
        ctx.fillText(nodeFormatValue(widget.value), width * 0.5, y + fieldHeight * 0.5);
      }
      ctx.restore();
    }

    function nodeOpenValueEditor(node, widget, event) {
      if (!nodeUi.canvas) return;
      const raw = node.properties.params ? node.properties.params.value : 0;
      const current = String(Number(raw) || 0);
      const dialog = nodeUi.canvas.prompt("Value", current, (text) => {
        const parsed = nodeParseValue(text);
        if (parsed === null) return; // empty or invalid: keep the old value
        nodeSetParam(node, "value", parsed);
      }, event);
      if (!dialog) return;
      const input = dialog.querySelector("input.value");
      if (!input) return;
      setTimeout(() => {
        if (!dialog.parentNode || !input) return;
        input.focus();
        input.select();
      }, 12);
    }

    function nodeValueWidgetMouse(event, pos, node, widget) {
      if (node.flags && node.flags.collapsed) return false;
      if (event.type === NODE_POINTER + "down") {
        if (event.button !== undefined && event.button !== 0) return false;
        widget.__valueDrag = {
          startX: pos[0],
          startY: pos[1],
          startValue: Number(node.properties.params.value) || 0,
          moved: false
        };
        nodeRedraw();
        return true;
      }
      if (event.type === NODE_POINTER + "move") {
        const drag = widget.__valueDrag;
        if (!drag) return false;
        const dx = pos[0] - drag.startX;
        const dy = pos[1] - drag.startY;
        if (!drag.moved && Math.abs(dx) < 3 && Math.abs(dy) < 3) return true;
        drag.moved = true;
        nodeSetParam(node, "value", nodeValueScrubValue(drag.startValue, dx, event.shiftKey, event.ctrlKey));
        return true;
      }
      if (event.type === NODE_POINTER + "up") {
        const drag = widget.__valueDrag;
        widget.__valueDrag = null;
        if (!drag) return false;
        const dx = pos[0] - drag.startX;
        const dy = pos[1] - drag.startY;
        if (!drag.moved && Math.abs(dx) < 3 && Math.abs(dy) < 3) {
          nodeOpenValueEditor(node, widget, event);
        }
        nodeRedraw();
        return true;
      }
      return false;
    }

    function nodeDrawInfoWidget(ctx, node, width, y, widget) {
      const margin = NODE_STYLE.fieldMargin;
      const padding = NODE_STYLE.fieldPadding;
      const maxWidth = Math.max(20, width - margin * 2 - padding * 2);
      const lines = nodeWrapCanvasText(
        ctx, widget.value || "—", maxWidth, 2
      );
      ctx.save();
      ctx.font = `${NODE_STYLE.smallTextSize}px Arial`;
      ctx.textBaseline = "top";
      ctx.textAlign = "left";
      ctx.fillStyle = widget.__error ? NODE_STYLE.errorText : NODE_STYLE.fieldLabel;
      const startY = y + NODE_STYLE.fieldInsetY;
      lines.forEach((line, index) => {
        ctx.fillText(
          nodeFitCanvasText(ctx, line, maxWidth),
          margin + padding,
          startY + index * NODE_STYLE.infoLineHeight
        );
      });
      ctx.restore();
    }

    function nodeDrawRampWidget(ctx, node, width, y, height, widget) {
      const params = node.properties.params;
      const stops = Array.isArray(params.stops) ? params.stops : [];
      const interpolation = params.interpolation || "linear";
      const colorMode = params.color_mode || "rgb";
      const hueInterp = params.hue_interp || "near";
      const margin = NODE_STYLE.fieldMargin;
      const barX = margin;
      const barY = y + NODE_STYLE.fieldInsetY;
      const barH = NODE_STYLE.colorBarHeight;
      const barW = Math.max(20, width - margin * 2);
      widget.__bar = { x: barX, y: barY, w: barW, h: barH };
      ctx.save();
      nodeFieldShape(ctx, barX, barY, barW, barH);
      ctx.fillStyle = NODE_STYLE.field;
      ctx.fill();
      const grad = ctx.createLinearGradient(barX, 0, barX + barW, 0);
      for (const sample of nodeRampSamples(stops, interpolation, colorMode, hueInterp, 24)) {
        grad.addColorStop(nodeClamp(sample.pos, 0, 1), nodeRgbToCss(sample.color, sample.alpha));
      }
      ctx.beginPath();
      ctx.roundRect(barX + 1, barY + 1, barW - 2, barH - 2,
        [Math.max(1, NODE_STYLE.fieldRadius - 1)]);
      ctx.fillStyle = grad;
      ctx.fill();
      ctx.beginPath();
      ctx.roundRect(barX, barY, barW, barH);
      ctx.strokeStyle = NODE_STYLE.bodyOutline;
      ctx.lineWidth = NODE_STYLE.outlineWidth;
      ctx.stroke();
      const selected = Math.max(0, Math.min(stops.length - 1, Number(node.__rampSelected) || 0));
      stops.forEach((stop, index) => {
        const x = barX + nodeClamp(Number(stop.pos) || 0, 0, 1) * barW;
        ctx.beginPath();
        ctx.moveTo(x, barY + barH + 1);
        ctx.lineTo(x - NODE_STYLE.rampMarkerHalf, barY + barH + NODE_STYLE.rampMarkerDrop);
        ctx.lineTo(x + NODE_STYLE.rampMarkerHalf, barY + barH + NODE_STYLE.rampMarkerDrop);
        ctx.closePath();
        ctx.fillStyle = nodeRgbToCss(stop.color || [0, 0, 0], stop.alpha === undefined ? 1 : stop.alpha);
        ctx.fill();
        ctx.strokeStyle = index === selected ? NODE_STYLE.selectedOutline : NODE_STYLE.rampMarkerOutline;
        ctx.lineWidth = index === selected ? NODE_STYLE.checkboxWidth : NODE_STYLE.outlineWidth;
        ctx.stroke();
      });
      ctx.lineWidth = NODE_STYLE.outlineWidth;
      ctx.fillStyle = NODE_STYLE.fieldText;
      ctx.font = `${NODE_STYLE.textSize}px Arial`;
      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";
      const stop = stops[selected];
      const text = stop
        ? `Stop ${stops.length ? selected + 1 : 0}/${stops.length} · pos ${Number(stop.pos).toFixed(2)} · alpha ${Number(stop.alpha).toFixed(2)}`
        : "Click the bar to add a stop";
      ctx.fillText(text, barX, barY + barH + NODE_STYLE.rampTextGap + NODE_STYLE.textSize);
      ctx.fillStyle = NODE_STYLE.fieldLabel;
      ctx.font = `${NODE_STYLE.smallTextSize}px Arial`;
      ctx.fillText("Click to edit · drag markers to move", barX,
        barY + barH + NODE_STYLE.rampTextGap + NODE_STYLE.textSize + NODE_STYLE.rampHintGap);
      ctx.restore();
    }

    function nodeRampWidgetMouse(event, pos, node, widget) {
      const params = node.properties.params;
      if (!Array.isArray(params.stops)) params.stops = nodeDeepCopy(nodeUi.catalogByType["color.ramp"].params.find((p) => p.key === "stops").default);
      const stops = params.stops;
      const bar = widget.__bar || {
        x: NODE_STYLE.fieldMargin,
        y: (widget.last_y || 0) + NODE_STYLE.fieldInsetY,
        w: Math.max(20, node.size[0] - NODE_STYLE.fieldMargin * 2),
        h: NODE_STYLE.colorBarHeight
      };
      const x = pos[0], y = pos[1];
      const inBar = x >= bar.x - NODE_STYLE.hitPadding && x <= bar.x + bar.w + NODE_STYLE.hitPadding &&
        y >= bar.y - NODE_STYLE.hitPadding && y <= bar.y + bar.h + NODE_STYLE.rampMarkerDrop + NODE_STYLE.hitPadding;
      if (event.type === NODE_POINTER + "down") {
        if ((event.button !== undefined && event.button !== 0) || !inBar) return false;
        const fac = nodeClamp((x - bar.x) / bar.w, 0, 1);
        let nearest = -1, distance = Infinity;
        stops.forEach((stop, index) => {
          const d = Math.abs((bar.x + nodeClamp(Number(stop.pos) || 0, 0, 1) * bar.w) - x);
          if (d < distance) { distance = d; nearest = index; }
        });
        if (nearest >= 0 && distance <= NODE_STYLE.rampHitRadius) {
          node.__rampSelected = nearest;
        } else {
          if (stops.length >= 32) {
            showNodeToast("A ramp can hold at most 32 stops.");
            return true;
          }
          const value = nodeRampValueAt(stops, fac, params.interpolation || "linear", params.color_mode || "rgb", params.hue_interp || "near");
          stops.push({ pos: fac, color: value.color, alpha: value.alpha });
          node.__rampSelected = stops.length - 1;
          nodeQueueParam(node, "stops", stops);
        }
        node.__rampDrag = node.__rampSelected;
        openNodeRampEditor(node);
        nodeRedraw();
        return true;
      }
      if (event.type === NODE_POINTER + "move") {
        if (node.__rampDrag === undefined || node.__rampDrag === null) return false;
        const index = node.__rampDrag;
        if (!stops[index]) return false;
        stops[index].pos = nodeClamp((x - bar.x) / bar.w, 0, 1);
        node.__rampSelected = index;
        nodeQueueParam(node, "stops", stops);
        if (nodeUi.rampNode === node) nodeRenderRampEditor();
        return true;
      }
      if (event.type === NODE_POINTER + "up") {
        if (node.__rampDrag === undefined || node.__rampDrag === null) return false;
        const moved = stops[node.__rampDrag];
        node.__rampDrag = null;
        if (moved) {
          const decorated = stops.map((stop, index) => ({ stop, index }));
          decorated.sort((a, b) => Number(a.stop.pos) - Number(b.stop.pos) || a.index - b.index);
          stops.length = 0;
          for (const item of decorated) stops.push(item.stop);
          node.__rampSelected = stops.indexOf(moved);
          nodeQueueParam(node, "stops", stops);
        }
        if (nodeUi.rampNode === node) nodeRenderRampEditor();
        return true;
      }
      return false;
    }

    function nodeDrawButtonWidget(ctx, node, width, y, height) {
      const down = !!node.__buttonDown;
      const toggle = (node.properties.params.mode || "hold") === "toggle";
      const label = toggle ? (down ? "TOGGLE · ON" : "TOGGLE") : (down ? "HELD" : "HOLD");
      const margin = NODE_STYLE.fieldMargin;
      const barY = y + NODE_STYLE.fieldInsetY;
      const barH = Math.max(NODE_STYLE.colorBarHeight, height - NODE_STYLE.fieldInsetY * 2);
      ctx.save();
      nodeFieldShape(ctx, margin, barY, width - margin * 2, barH);
      ctx.fillStyle = down ? NODE_STYLE.sliderFill : NODE_STYLE.field;
      ctx.fill();
      ctx.strokeStyle = down ? NODE_STYLE.activeOutline : NODE_STYLE.bodyOutline;
      ctx.lineWidth = down ? NODE_STYLE.checkboxWidth : NODE_STYLE.outlineWidth;
      ctx.stroke();
      ctx.fillStyle = NODE_STYLE.fieldText;
      ctx.font = `${NODE_STYLE.textSize}px Arial`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(label, width / 2, barY + barH / 2);
      ctx.restore();
    }

    function nodeSendButton(node, down) {
      const id = nodeOurId(node);
      if (!id) return;
      node.__buttonDown = !!down;
      sendMsg({ type: "node_button", id, down: !!down });
      nodeRedraw();
    }

    function nodePressButton(node) {
      if (node.__buttonDown) return;
      node.__buttonDownAt = Date.now();
      nodeSendButton(node, true);
      if ((node.properties.params.mode || "hold") === "toggle") {
        clearTimeout(node.__buttonReleaseTimer);
        node.__buttonReleaseTimer = setTimeout(() => nodeReleaseButton(node, true), 140);
      }
    }

    function nodeReleaseButton(node, force) {
      if (!node || !node.__buttonDown) return;
      if (!force && (node.properties.params.mode || "hold") === "toggle") {
        const elapsed = Date.now() - (node.__buttonDownAt || 0);
        if (elapsed < 140) {
          clearTimeout(node.__buttonReleaseTimer);
          node.__buttonReleaseTimer = setTimeout(() => nodeReleaseButton(node, true), 140 - elapsed);
          return;
        }
      }
      clearTimeout(node.__buttonReleaseTimer);
      node.__buttonReleaseTimer = null;
      nodeSendButton(node, false);
    }

    function nodeButtonWidgetMouse(event, pos, node) {
      const barY = (event.type === NODE_POINTER + "down" ? (node.widgets.find((w) => w.__buttonWidget)?.last_y || 0) : 0) + 5;
      void barY;
      if (event.type === NODE_POINTER + "down") {
        if (event.button !== undefined && event.button !== 0) return false;
        nodePressButton(node);
        return true;
      }
      if (event.type === NODE_POINTER + "up" || event.type === NODE_POINTER + "leave") {
        nodeReleaseButton(node, false);
        return true;
      }
      if (event.type === NODE_POINTER + "move" && node.__buttonDown) {
        if (pos[1] < 0 || pos[1] > node.size[1]) nodeReleaseButton(node, false);
        return true;
      }
      return false;
    }

    function nodeReleaseAllButtons() {
      if (!nodeUi.graph) return;
      for (const node of nodeUi.graph._nodes || []) if (node.__buttonDown) nodeReleaseButton(node, true);
    }

    function nodeMakeClass(entry) {
      function NodeType() {
        this.title = entry.title;
        this.properties = { ourId: 0, params: nodeEntryDefaults(entry), muted: false };
        this.serialize_widgets = false;
        for (const output of entry.outputs || []) this.addOutput(output.name, output.type);
        for (const input of entry.inputs || []) this.addInput(input.name, input.type);
        nodeAddWidgets(this, entry);
        this.setSize(this.computeSize());
      }
      NodeType.title = entry.title;
      NodeType.desc = `Light Controller ${entry.category} node`;
      NodeType.category = entry.category;
      NodeType.color = NODE_STYLE.bodyOutline;
      NodeType.bgcolor = NODE_STYLE.body;
      NodeType.title_color = NODE_STYLE.header[entry.category] || NODE_STYLE.body;
      NodeType.title_text_color = NODE_STYLE.titleText;
      NodeType.shape = LiteGraph.ROUND_SHAPE;
      if (entry.type === "input.value") {
        // Blender-sized value field: narrower than the default widget node.
        NodeType.prototype.computeSize = function (out) {
          const size = LiteGraph.LGraphNode.prototype.computeSize.call(this, out);
          size[0] = NODE_STYLE.valueNodeWidth;
          return size;
        };
      }
      NodeType.prototype.getConnectionPos = function (isInput, slotNumber, out) {
        if (this.flags && this.flags.collapsed) {
          return LiteGraph.LGraphNode.prototype.getConnectionPos.call(this, isInput, slotNumber, out);
        }
        out = out || new Float32Array(2);
        out[0] = this.pos[0] + (isInput ? 0 : this.size[0]);
        out[1] = this.pos[1] + (Number(slotNumber) + 0.7) * NODE_STYLE.slotHeight +
          (this.constructor.slot_start_y || 0);
        return out;
      };
      NodeType.prototype.onDrawTitleBar = function (ctx, titleHeight, size) {
        const radius = NODE_STYLE.radius;
        ctx.beginPath();
        ctx.roundRect(0, -titleHeight, size[0] + 1, titleHeight,
          this.flags && this.flags.collapsed ? [radius] : [radius, radius, 0, 0]);
        ctx.fillStyle = NODE_STYLE.header[this.constructor.category] || NODE_STYLE.body;
        ctx.fill();
      };
      NodeType.prototype.onDrawTitleBox = function (ctx, titleHeight) {
        const cx = titleHeight * 0.5;
        const cy = -titleHeight * 0.5;
        const size = NODE_STYLE.titleChevronSize;
        ctx.beginPath();
        if (this.flags && this.flags.collapsed) {
          ctx.moveTo(cx - size, cy + size * 0.5);
          ctx.lineTo(cx, cy - size * 0.5);
          ctx.lineTo(cx + size, cy + size * 0.5);
        } else {
          ctx.moveTo(cx - size, cy - size * 0.5);
          ctx.lineTo(cx, cy + size * 0.5);
          ctx.lineTo(cx + size, cy - size * 0.5);
        }
        ctx.strokeStyle = this.mouseOver ? NODE_STYLE.activeOutline : NODE_STYLE.titleText;
        ctx.lineWidth = NODE_STYLE.titleChevronWidth;
        ctx.stroke();
      };
      NodeType.prototype.onDrawForeground = function (ctx) {
        if (this.properties && this.properties.muted) nodeDrawMuted(this, ctx);
      };
      NodeType.prototype.onDrawBackground = function (ctx, graphCanvas) {
        if (this.flags && this.flags.collapsed) return;
        ctx.beginPath();
        if (graphCanvas && graphCanvas.ds.scale < 0.5) {
          ctx.rect(0, 0, this.size[0], this.size[1]);
        } else {
          ctx.roundRect(0, 0, this.size[0], this.size[1], [NODE_STYLE.radius]);
        }
        ctx.strokeStyle = NODE_STYLE.bodyOutline;
        ctx.lineWidth = NODE_STYLE.outlineWidth;
        ctx.stroke();
      };
      return NodeType;
    }

    // Muted node (M key, like Blender): greyed out with a red pass-through
    // line. The engine passes a matching input through, or outputs 0.
    function nodeDrawMuted(node, ctx) {
      const titleHeight = LiteGraph.NODE_TITLE_HEIGHT;
      const collapsed = !!(node.flags && node.flags.collapsed);
      const width = collapsed ? (node._collapsed_width || LiteGraph.NODE_COLLAPSED_WIDTH) : node.size[0];
      const height = collapsed ? 0 : node.size[1];
      ctx.save();
      ctx.beginPath();
      ctx.roundRect(0, -titleHeight, width + 1, height + titleHeight, [NODE_STYLE.radius]);
      ctx.fillStyle = NODE_STYLE.mutedShade;
      ctx.fill();
      if (!collapsed && node.inputs && node.inputs.length && node.outputs && node.outputs.length) {
        const y = (Math.min(node.inputs.length, node.outputs.length) > 0 ? 0.7 : 0.5) * NODE_STYLE.slotHeight;
        ctx.beginPath();
        ctx.moveTo(0, y);
        ctx.lineTo(width, y);
        ctx.strokeStyle = NODE_STYLE.mutedLine;
        ctx.lineWidth = NODE_STYLE.linkWidth;
        ctx.stroke();
      }
      ctx.font = `bold ${NODE_STYLE.smallTextSize}px sans-serif`;
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      ctx.fillStyle = NODE_STYLE.mutedLine;
      ctx.fillText("MUTED", width - 8, -titleHeight * 0.5);
      ctx.restore();
    }

    // Toggle mute on the selected nodes (or the one under the pointer).
    // Mixed selection: mute all unless all are already muted.
    function nodeToggleMuteSelected() {
      if (!nodeUi.canvas || !nodeUi.graph) return false;
      let list = Object.values(nodeUi.canvas.selected_nodes || {});
      if (!list.length && nodeUi.canvas.node_over) list = [nodeUi.canvas.node_over];
      list = list.filter((node) => node && node.properties);
      if (!list.length) return false;
      const mute = !list.every((node) => node.properties.muted);
      for (const node of list) node.properties.muted = mute;
      nodeRedraw();
      scheduleNodeStructural();
      return true;
    }

    function nodeRegisterCatalogTypes() {
      if (!window.LiteGraph) return false;
      LiteGraph.clearRegisteredTypes();
      LiteGraph.auto_sort_node_types = true;
      for (const entry of nodeUi.catalog || []) {
        const ctor = nodeMakeClass(entry);
        LiteGraph.registerNodeType(entry.type, ctor);
        ctor.category = entry.category;
        ctor.title = entry.title;
      }
      return true;
    }

    function nodeFieldShape(ctx, x, y, width, height) {
      const radius = Math.min(NODE_STYLE.fieldRadius, height * 0.5);
      ctx.beginPath();
      ctx.roundRect(x, y, width, height, [radius]);
    }

    function nodeWidgetNumberText(widget) {
      const precision = widget.options && widget.options.precision !== undefined
        ? widget.options.precision
        : 3;
      return Number(widget.value).toFixed(precision);
    }

    function nodeWidgetDisplayValue(widget) {
      let value = widget.value;
      const values = widget.options && widget.options.values;
      if (values) {
        const list = values.constructor === Function ? values() : values;
        if (list && list.constructor !== Array) value = list[widget.value];
      }
      return String(value);
    }

    // ---- Value field pure helpers (kept free of page state for plain-Node tests) ----
    function nodeCompactValue(value) {
      return Number(value).toExponential(2);
    }

    function nodeFormatValue(value) {
      const number = Number(value);
      if (!Number.isFinite(number)) return "0.000";
      const magnitude = Math.abs(number);
      // Stay inside the field for tiny and huge magnitudes; the normal range
      // keeps exactly three decimals.
      if (magnitude >= 100000 || (magnitude > 0 && magnitude < 0.001)) {
        return nodeCompactValue(number);
      }
      const rounded = Math.round(number * 1000) / 1000;
      if (rounded === 0) return "0.000";
      return rounded.toFixed(3);
    }

    function nodeParseValue(text) {
      const raw = String(text === null || text === undefined ? "" : text).trim();
      if (!raw) return null;
      const number = Number(raw);
      return Number.isFinite(number) ? number : null;
    }

    function nodeValueScrubStep(shiftKey, ctrlKey) {
      if (ctrlKey) return 0.1;
      if (shiftKey) return 0.001;
      return 0.01;
    }

    function nodeValueScrubValue(start, deltaPixels, shiftKey, ctrlKey) {
      const value = Number(start) + Number(deltaPixels) * nodeValueScrubStep(shiftKey, ctrlKey);
      return ctrlKey ? Math.round(value * 10) / 10 : value;
    }

    function nodeDrawNodeWidgets(node, posY, ctx, activeWidget) {
      if (!node.widgets || !node.widgets.length) return 0;
      if (node.type === "output.light") {
        const group = node.widgets.find((item) => item.__paramKey === "target");
        const target = node.inputs && node.inputs[5];
        if (group) group.disabled = !!(target && target.link !== null && target.link !== undefined);
      }
      const width = node.size[0];
      const H = LiteGraph.NODE_WIDGET_HEIGHT;
      const showText = this.ds.scale > 0.5;
      const margin = NODE_STYLE.fieldMargin;
      const padding = NODE_STYLE.fieldPadding;
      let y = posY + 2;
      ctx.save();
      ctx.globalAlpha = this.editor_alpha;
      for (const widget of node.widgets) {
        if (widget.y) y = widget.y;
        widget.last_y = y;
        const widgetWidth = widget.width || width;
        const fieldWidth = Math.max(1, widgetWidth - margin * 2);
        const fieldColor = activeWidget === widget ? NODE_STYLE.fieldActive : NODE_STYLE.field;
        if (widget.disabled) ctx.globalAlpha *= 0.5;
        const type = widget.type;
        if (type === "button") {
          if (widget.clicked) {
            widget.clicked = false;
            this.dirty_canvas = true;
          }
          nodeFieldShape(ctx, margin, y, fieldWidth, H);
          ctx.fillStyle = fieldColor;
          ctx.fill();
          ctx.lineWidth = NODE_STYLE.outlineWidth;
          ctx.strokeStyle = NODE_STYLE.bodyOutline;
          ctx.stroke();
          if (showText) {
            ctx.fillStyle = NODE_STYLE.fieldText;
            ctx.font = `${NODE_STYLE.textSize}px Arial`;
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText(widget.label || widget.name, widgetWidth * 0.5, y + H * 0.5);
          }
        } else if (type === "toggle") {
          nodeFieldShape(ctx, margin, y, fieldWidth, H);
          ctx.fillStyle = fieldColor;
          ctx.fill();
          ctx.lineWidth = NODE_STYLE.outlineWidth;
          ctx.strokeStyle = NODE_STYLE.bodyOutline;
          ctx.stroke();
          if (showText) {
            ctx.fillStyle = NODE_STYLE.fieldLabel;
            ctx.font = `${NODE_STYLE.textSize}px Arial`;
            ctx.textAlign = "left";
            ctx.textBaseline = "middle";
            ctx.fillText(widget.label || widget.name, margin + padding, y + H * 0.5);
          }
          const box = NODE_STYLE.checkboxSize;
          const boxX = widgetWidth - margin - padding - box;
          const boxY = y + (H - box) * 0.5;
          ctx.beginPath();
          ctx.roundRect(boxX, boxY, box, box, [Math.min(3, NODE_STYLE.fieldRadius)]);
          ctx.fillStyle = widget.value ? NODE_STYLE.sliderFill : fieldColor;
          ctx.fill();
          ctx.strokeStyle = NODE_STYLE.fieldLabel;
          ctx.lineWidth = NODE_STYLE.outlineWidth;
          ctx.stroke();
          if (widget.value) {
            ctx.beginPath();
            ctx.moveTo(boxX + box * 0.22, boxY + box * 0.52);
            ctx.lineTo(boxX + box * 0.43, boxY + box * 0.73);
            ctx.lineTo(boxX + box * 0.78, boxY + box * 0.28);
            ctx.lineWidth = NODE_STYLE.checkboxWidth;
            ctx.strokeStyle = NODE_STYLE.fieldText;
            ctx.stroke();
          }
        } else if (type === "number" || type === "combo" || type === "slider") {
          nodeFieldShape(ctx, margin, y, fieldWidth, H);
          ctx.fillStyle = fieldColor;
          ctx.fill();
          const options = widget.options || {};
          if (type === "number" || type === "slider") {
            const min = Number(options.min);
            const max = Number(options.max);
            if (Number.isFinite(min) && Number.isFinite(max) && max > min) {
              const ratio = nodeClamp((Number(widget.value) - min) / (max - min), 0, 1);
              ctx.save();
              nodeFieldShape(ctx, margin, y, fieldWidth, H);
              ctx.clip();
              ctx.fillStyle = NODE_STYLE.sliderFill;
              ctx.fillRect(margin, y, fieldWidth * ratio, H);
              ctx.restore();
            }
          }
          nodeFieldShape(ctx, margin, y, fieldWidth, H);
          ctx.lineWidth = NODE_STYLE.outlineWidth;
          ctx.strokeStyle = NODE_STYLE.bodyOutline;
          ctx.stroke();
          if (showText) {
            ctx.font = `${NODE_STYLE.textSize}px Arial`;
            ctx.textBaseline = "middle";
            ctx.textAlign = "left";
            ctx.fillStyle = NODE_STYLE.fieldLabel;
            ctx.fillText(widget.label || widget.name, margin + padding, y + H * 0.5);
            ctx.textAlign = "right";
            ctx.fillStyle = NODE_STYLE.fieldText;
            const right = widgetWidth - margin - padding - (type === "combo" ? NODE_STYLE.comboArrowSpace : 0);
            ctx.fillText(type === "combo" ? nodeWidgetDisplayValue(widget) : nodeWidgetNumberText(widget), right, y + H * 0.5);
            if (type === "combo") {
              const size = NODE_STYLE.comboArrowSize;
              const ax = widgetWidth - margin - padding - size * 2;
              const ay = y + H * 0.5 - size * 0.5;
              ctx.beginPath();
              ctx.moveTo(ax, ay);
              ctx.lineTo(ax + size * 2, ay);
              ctx.lineTo(ax + size, ay + size);
              ctx.closePath();
              ctx.fillStyle = NODE_STYLE.fieldLabel;
              ctx.fill();
            }
          }
        } else if (type === "string" || type === "text") {
          nodeFieldShape(ctx, margin, y, fieldWidth, H);
          ctx.fillStyle = fieldColor;
          ctx.fill();
          ctx.lineWidth = NODE_STYLE.outlineWidth;
          ctx.strokeStyle = NODE_STYLE.bodyOutline;
          ctx.stroke();
          if (showText) {
            ctx.font = `${NODE_STYLE.textSize}px Arial`;
            ctx.textBaseline = "middle";
            ctx.textAlign = "left";
            ctx.fillStyle = NODE_STYLE.fieldLabel;
            ctx.fillText(widget.label || widget.name, margin + padding, y + H * 0.5);
            ctx.textAlign = "right";
            ctx.fillStyle = NODE_STYLE.fieldText;
            ctx.fillText(String(widget.value).slice(0, 30), widgetWidth - margin - padding, y + H * 0.5);
          }
        } else if (widget.draw) {
          widget.draw(ctx, node, widgetWidth, y, H);
        }
        ctx.globalAlpha = this.editor_alpha;
        y += (widget.computeSize ? widget.computeSize(widgetWidth)[1] : H) + NODE_STYLE.widgetGap;
      }
      ctx.restore();
      ctx.textAlign = "left";
      return 0;
    }

    function nodeDrawCanvasGrid(canvas, ctx, area) {
      const scale = canvas.ds.scale || 1;
      ctx.save();
      ctx.fillStyle = NODE_STYLE.canvasBg;
      ctx.fillRect(area[0], area[1], area[2], area[3]);
      const drawLines = (spacing, color, lineWidth) => {
        ctx.beginPath();
        const startX = Math.floor(area[0] / spacing) * spacing;
        const startY = Math.floor(area[1] / spacing) * spacing;
        const endX = area[0] + area[2];
        const endY = area[1] + area[3];
        for (let x = startX; x <= endX; x += spacing) {
          ctx.moveTo(x, area[1]);
          ctx.lineTo(x, endY);
        }
        for (let y = startY; y <= endY; y += spacing) {
          ctx.moveTo(area[0], y);
          ctx.lineTo(endX, y);
        }
        ctx.strokeStyle = color;
        ctx.lineWidth = lineWidth / scale;
        ctx.stroke();
      };
      if (NODE_STYLE.gridStep * scale >= 6) {
        drawLines(NODE_STYLE.gridStep, NODE_STYLE.gridMinor, NODE_STYLE.gridLineWidth);
      }
      drawLines(NODE_STYLE.gridStep * NODE_STYLE.gridMajorEvery, NODE_STYLE.gridMajor, NODE_STYLE.gridMajorLineWidth);
      ctx.restore();
    }

    function nodeDrawNodeSockets(ctx, node, scale) {
      const radius = NODE_STYLE.socketRadius;
      const pos = new Float32Array(2);
      const drawSlots = (isInput, slots) => {
        for (let i = 0; i < slots.length; i++) {
          const slot = slots[i];
          node.getConnectionPos(isInput, i, pos);
          const x = pos[0] - node.pos[0];
          const y = pos[1] - node.pos[1];
          ctx.beginPath();
          ctx.arc(x, y, radius, 0, Math.PI * 2);
          ctx.fillStyle = NODE_STYLE.socket[slot.type] || NODE_STYLE.socket.float;
          ctx.fill();
          ctx.lineWidth = NODE_STYLE.socketOutlineWidth / Math.max(0.5, scale || 1);
          ctx.strokeStyle = NODE_STYLE.socketOutline;
          ctx.stroke();
        }
      };
      if (node.inputs) drawSlots(true, node.inputs);
      if (node.outputs) drawSlots(false, node.outputs);
    }

    function nodePatchLiteGraphOnce() {
      if (!window.LiteGraph || LiteGraph.__lightControllerPatched) return;
      LiteGraph.__lightControllerPatched = true;
      LiteGraph.NODE_TITLE_HEIGHT = NODE_STYLE.titleHeight;
      LiteGraph.NODE_TITLE_TEXT_Y = NODE_STYLE.titleTextY;
      LiteGraph.NODE_SLOT_HEIGHT = NODE_STYLE.slotHeight;
      LiteGraph.NODE_WIDGET_HEIGHT = NODE_STYLE.widgetHeight;
      LiteGraph.NODE_TEXT_SIZE = NODE_STYLE.textSize;
      LiteGraph.NODE_TITLE_COLOR = NODE_STYLE.titleText;
      LiteGraph.NODE_SELECTED_TITLE_COLOR = NODE_STYLE.activeOutline;
      LiteGraph.NODE_TEXT_COLOR = NODE_STYLE.fieldLabel;
      LiteGraph.NODE_DEFAULT_COLOR = NODE_STYLE.bodyOutline;
      LiteGraph.NODE_DEFAULT_BGCOLOR = NODE_STYLE.body;
      LiteGraph.NODE_DEFAULT_BOXCOLOR = NODE_STYLE.fieldLabel;
      LiteGraph.NODE_BOX_OUTLINE_COLOR = NODE_STYLE.selectedOutline;
      LiteGraph.WIDGET_BGCOLOR = NODE_STYLE.field;
      LiteGraph.WIDGET_OUTLINE_COLOR = NODE_STYLE.bodyOutline;
      LiteGraph.WIDGET_TEXT_COLOR = NODE_STYLE.fieldText;
      LiteGraph.WIDGET_SECONDARY_TEXT_COLOR = NODE_STYLE.fieldLabel;
      const originalValid = LiteGraph.isValidConnection;
      LiteGraph.isValidConnection = function (a, b) {
        if (a === "dmx" || b === "dmx") return a === "dmx" && b === "dmx";
        if (a === "float" && b === "color") return true;
        if (a === "color" && b === "float") return false;
        return originalValid.apply(this, arguments);
      };
      const originalConnect = LiteGraph.LGraphNode.prototype.connect;
      LiteGraph.LGraphNode.prototype.connect = function (slot, targetNode, targetSlot) {
        const output = this.outputs && this.outputs[slot];
        let index = targetSlot;
        if (typeof index === "string" && targetNode && targetNode.findInputSlot) {
          index = targetNode.findInputSlot(index);
        }
        const input = targetNode && targetNode.inputs && targetNode.inputs[index];
        if (output && input && output.type === "color" && input.type === "float") {
          showNodeToast("Color output cannot feed a Float input. Use Separate RGB.");
          return null;
        }
        if (output && input && (output.type === "dmx" || input.type === "dmx") &&
            !(output.type === "dmx" && input.type === "dmx")) {
          showNodeToast("DMX Target only connects to DMX Target");
          return null;
        }
        return originalConnect.apply(this, arguments);
      };
      LiteGraph.LGraphCanvas.link_type_colors["float"] = NODE_STYLE.socket.float;
      LiteGraph.LGraphCanvas.link_type_colors["color"] = NODE_STYLE.socket.color;
      LiteGraph.LGraphCanvas.link_type_colors["dmx"] = NODE_STYLE.socket.dmx;
      LiteGraph.LGraphCanvas.prototype.drawNodeWidgets = nodeDrawNodeWidgets;
      const originalDrawNode = LiteGraph.LGraphCanvas.prototype.drawNode;
      LiteGraph.LGraphCanvas.prototype.drawNode = function (node, ctx) {
        originalDrawNode.call(this, node, ctx);
        if (!this.live_mode && !node.flags.collapsed && (node.inputs || node.outputs)) {
          nodeDrawNodeSockets(ctx, node, this.ds.scale);
        }
      };
    }

    function nodeSetupRampControls() {
      if (nodeUi.rampControlsReady) return;
      nodeUi.rampControlsReady = true;
      const interp = document.getElementById("nodeRampInterp");
      const mode = document.getElementById("nodeRampMode");
      const hue = document.getElementById("nodeRampHue");
      const preset = document.getElementById("nodeRampPreset");
      const pos = document.getElementById("nodeRampPos");
      const alpha = document.getElementById("nodeRampAlpha");
      if (interp) interp.addEventListener("change", () => {
        if (nodeUi.rampNode) nodeSetParam(nodeUi.rampNode, "interpolation", interp.value);
      });
      if (mode) mode.addEventListener("change", () => {
        if (nodeUi.rampNode) nodeSetParam(nodeUi.rampNode, "color_mode", mode.value);
      });
      if (hue) hue.addEventListener("change", () => {
        if (nodeUi.rampNode) nodeSetParam(nodeUi.rampNode, "hue_interp", hue.value);
      });
      if (preset) preset.addEventListener("change", () => {
        const node = nodeUi.rampNode;
        if (!node || !preset.value) return;
        const entry = nodeUi.catalogByType["color.ramp"];
        const source = entry && entry.presets ? entry.presets[preset.value] : null;
        if (!source) return;
        node.properties.params.stops = nodeDeepCopy(source.stops);
        node.properties.params.interpolation = source.interpolation || "linear";
        node.properties.params.color_mode = source.color_mode || "rgb";
        node.properties.params.hue_interp = source.hue_interp || "near";
        node.__rampSelected = 0;
        nodeSyncWidgets(node);
        for (const key of ["stops", "interpolation", "color_mode", "hue_interp"]) {
          nodeQueueParam(node, key, node.properties.params[key]);
        }
        nodeRenderRampEditor();
        nodeRedraw();
      });
      const livePos = () => {
        const node = nodeUi.rampNode;
        if (!node) return;
        const stops = node.properties.params.stops || [];
        const stop = stops[node.__rampSelected || 0];
        if (!stop) return;
        stop.pos = nodeClamp(Number(pos.value) || 0, 0, 1);
        nodeQueueParam(node, "stops", stops);
        const preview = document.getElementById("nodeRampPreview");
        if (preview) preview.style.background = nodeRampCss(stops, node.properties.params.interpolation, node.properties.params.color_mode, node.properties.params.hue_interp);
        nodeRedraw();
      };
      const liveAlpha = () => {
        const node = nodeUi.rampNode;
        if (!node) return;
        const stops = node.properties.params.stops || [];
        const stop = stops[node.__rampSelected || 0];
        if (!stop) return;
        stop.alpha = nodeClamp(Number(alpha.value) || 0, 0, 1);
        nodeQueueParam(node, "stops", stops);
        const preview = document.getElementById("nodeRampPreview");
        if (preview) preview.style.background = nodeRampCss(stops, node.properties.params.interpolation, node.properties.params.color_mode, node.properties.params.hue_interp);
        const swatch = document.getElementById("nodeRampSwatch");
        if (swatch) swatch.style.background = nodeRgbToCss(stop.color, stop.alpha);
        nodeRedraw();
      };
      if (pos) {
        pos.addEventListener("input", livePos);
        pos.addEventListener("change", () => nodeRenderRampEditor());
      }
      if (alpha) {
        alpha.addEventListener("input", liveAlpha);
        alpha.addEventListener("change", () => nodeRenderRampEditor());
      }
    }

    function openNodeRampEditor(node) {
      nodeUi.rampNode = node;
      if (!Number.isInteger(node.__rampSelected)) node.__rampSelected = 0;
      // Select the node before LiteGraph's widget click handler gets to its
      // select/deselect pass, otherwise the selection callback sees an empty
      // list for a moment and closes this overlay right after opening it.
      if (nodeUi.canvas && nodeUi.graph) nodeUi.canvas.selectNodes([node], true);
      const editor = document.getElementById("nodeRampEditor");
      if (editor) editor.hidden = false;
      nodeRenderRampEditor();
    }

    function closeNodeRampEditor() {
      nodeUi.rampNode = null;
      const editor = document.getElementById("nodeRampEditor");
      if (editor) editor.hidden = true;
      if (nodeUi.colorInput) {
        try { nodeUi.colorInput.remove(); } catch (err) {}
        nodeUi.colorInput = null;
      }
    }

    function nodeRenderRampEditor() {
      const node = nodeUi.rampNode;
      if (!node) return;
      const params = node.properties.params;
      const stops = Array.isArray(params.stops) ? params.stops : [];
      let selected = Number(node.__rampSelected) || 0;
      selected = nodeClamp(selected, 0, Math.max(0, stops.length - 1));
      node.__rampSelected = selected;
      const preview = document.getElementById("nodeRampPreview");
      if (preview) {
        preview.style.background = nodeRampCss(stops, params.interpolation || "linear", params.color_mode || "rgb", params.hue_interp || "near");
      }
      const list = document.getElementById("nodeRampStops");
      if (list) {
        list.textContent = "";
        stops.forEach((stop, index) => {
          const row = document.createElement("div");
          row.className = `node-ramp-stop${index === selected ? " is-selected" : ""}`;
          row.setAttribute("role", "listitem");
          row.addEventListener("click", () => {
            node.__rampSelected = index;
            nodeRenderRampEditor();
            nodeRedraw();
          });
          const chip = document.createElement("span");
          chip.className = "node-ramp-chip";
          chip.style.background = nodeRgbToCss(stop.color, stop.alpha);
          const pos = document.createElement("span");
          pos.className = "node-ramp-pos";
          pos.textContent = `pos ${Number(stop.pos).toFixed(3)}`;
          const alpha = document.createElement("span");
          alpha.className = "node-ramp-alpha";
          alpha.textContent = `A ${Number(stop.alpha).toFixed(2)}`;
          row.append(chip, pos, alpha);
          list.appendChild(row);
        });
      }
      const stop = stops[selected];
      const swatch = document.getElementById("nodeRampSwatch");
      if (swatch) swatch.style.background = stop ? nodeRgbToCss(stop.color, stop.alpha) : "#000";
      const posInput = document.getElementById("nodeRampPos");
      const alphaInput = document.getElementById("nodeRampAlpha");
      if (posInput && stop) posInput.value = Number(stop.pos).toFixed(3);
      if (alphaInput && stop) alphaInput.value = Number(stop.alpha).toFixed(2);
      const deleteBtn = document.getElementById("nodeRampDelete");
      if (deleteBtn) deleteBtn.disabled = stops.length <= 2;
      const interp = document.getElementById("nodeRampInterp");
      const mode = document.getElementById("nodeRampMode");
      const hue = document.getElementById("nodeRampHue");
      if (interp) interp.value = params.interpolation || "linear";
      if (mode) mode.value = params.color_mode || "rgb";
      if (hue) hue.value = params.hue_interp || "near";
      const preset = document.getElementById("nodeRampPreset");
      if (preset) {
        if (!preset.options.length) {
          const first = document.createElement("option");
          first.value = "";
          first.textContent = "Choose preset...";
          preset.appendChild(first);
          const entry = nodeUi.catalogByType["color.ramp"];
          for (const name of Object.keys(entry && entry.presets ? entry.presets : {})) {
            const option = document.createElement("option");
            option.value = name;
            option.textContent = name;
            preset.appendChild(option);
          }
        }
        preset.value = "";
      }
      const hint = document.getElementById("nodeRampHint");
      if (hint) hint.textContent = stops.length >= 32
        ? "32 stops is the maximum. Click the bar to add, drag markers to move."
        : "Click the bar to add a stop. Drag a marker to move it.";
    }

    function openNodeRampColor() {
      const node = nodeUi.rampNode;
      if (!node) return;
      const stops = node.properties.params.stops || [];
      const stop = stops[node.__rampSelected || 0];
      if (!stop) return;
      nodeOpenColorPicker(stop.color || [0, 0, 0], (rgb) => {
        stop.color = rgb.slice(0, 3);
        nodeQueueParam(node, "stops", stops);
        nodeRenderRampEditor();
      });
    }

    function deleteNodeRampStop() {
      const node = nodeUi.rampNode;
      if (!node) return;
      const stops = node.properties.params.stops || [];
      if (stops.length <= 2) {
        showNodeToast("A ramp needs at least two stops.", true);
        return;
      }
      const index = nodeClamp(Number(node.__rampSelected) || 0, 0, stops.length - 1);
      stops.splice(index, 1);
      node.__rampSelected = nodeClamp(index, 0, stops.length - 1);
      nodeQueueParam(node, "stops", stops);
      nodeRenderRampEditor();
      nodeRedraw();
    }

    function nodeOpenColorPicker(rgb, onInput) {
      const input = document.createElement("input");
      input.type = "color";
      input.value = nodeRgbToHex(rgb);
      input.style.cssText = "position:fixed;left:50%;top:50%;width:1px;height:1px;opacity:0;pointer-events:none;";
      document.body.appendChild(input);
      nodeUi.colorInput = input;
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        if (nodeUi.colorInput === input) nodeUi.colorInput = null;
        try { input.remove(); } catch (err) {}
      };
      input.addEventListener("input", () => onInput(nodeHexToRgb(input.value)));
      input.addEventListener("change", () => {
        onInput(nodeHexToRgb(input.value));
        setTimeout(finish, 0);
      });
      input.addEventListener("blur", () => setTimeout(finish, 150));
      try {
        if (typeof input.showPicker === "function") input.showPicker();
        else input.click();
      } catch (err) {
        input.click();
      }
    }

    nodeSetupRampControls();
    window.addEventListener("blur", nodeReleaseAllButtons);
    window.addEventListener("pointerup", nodeReleaseAllButtons);
    document.addEventListener("click", (event) => {
      if (!nodeUi.examplesOpen) return;
      const wrap = document.querySelector(".node-menu-wrap");
      if (wrap && !wrap.contains(event.target)) hideNodeExamplesMenu();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && nodeUi.examplesOpen) {
        hideNodeExamplesMenu();
        return;
      }
      if (event.key === "Escape" && nodeUi.rampNode) {
        closeNodeRampEditor();
        return;
      }
      if (!nodeUi.rampNode || (event.key !== "Delete" && event.key !== "Backspace")) return;
      const target = event.target;
      if (target && target.closest && target.closest("input, select, textarea, [contenteditable='true']")) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      deleteNodeRampStop();
    }, true);
    // NODE-UI-END
