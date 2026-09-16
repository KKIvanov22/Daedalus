import { PcbEditor } from "@/components/pcb-editor";

export default async function BoardEditorPage({ params }: PageProps<"/projects/[projectId]/boards/[boardId]">) { const { projectId, boardId } = await params; return <PcbEditor projectId={projectId} boardId={boardId} />; }
