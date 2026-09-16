import { KicadImport } from "@/components/kicad-import";
export default async function KicadImportPage({ params }: PageProps<"/projects/[projectId]/imports/kicad">) { const { projectId } = await params; return <KicadImport projectId={projectId} />; }
