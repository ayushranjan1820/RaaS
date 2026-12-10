import { render, screen } from "@testing-library/react";
import { ConfidenceMeter } from "./confidence-meter";
import { QuestionStatusPill } from "./status";

describe("ConfidenceMeter", () => {
  it("prints the value and states the threshold relation for assistive tech", () => {
    render(<ConfidenceMeter value={0.74} threshold={0.9} />);
    const meter = screen.getByRole("meter");
    expect(meter).toHaveAccessibleName("Confidence 74%, below the 90% review threshold");
    expect(screen.getByText("74%")).toBeInTheDocument();
  });

  it("shows a pending label when there is no score yet", () => {
    render(<ConfidenceMeter value={null} />);
    expect(screen.getByText("Pending")).toBeInTheDocument();
    expect(screen.queryByRole("meter")).not.toBeInTheDocument();
  });
});

describe("QuestionStatusPill", () => {
  it("always renders a text label, never color alone", () => {
    render(<QuestionStatusPill status="needs_review" />);
    expect(screen.getByText("Needs review")).toBeInTheDocument();
  });
});
