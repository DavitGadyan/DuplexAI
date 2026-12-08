import { WithRail } from "@/components/shell/Shell";
import { PageHeader } from "@/components/ui/primitives";
import { AgentCards, Conversation, EventLog, ResultCards, SessionControls, TaskCards } from "@/components/voice/panels";

export const metadata = { title: "Conversation" };

export default function ConversationPage() {
  return (
    <WithRail
      header={<PageHeader title="Agent conversation" subtitle="Talk to the voice agent in real time. Slow work is delegated to the reasoning agent and reported back when it is done." />}
      rail={<><SessionControls compact /><AgentCards /><EventLog rows={8} /><TaskCards limit={5} /></>}>
      <Conversation tall />
      <div className="mt-5"><ResultCards /></div>
    </WithRail>
  );
}
