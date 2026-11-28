// One sentence on what may be entered and where it goes, per model setup. The badge and the input form both use it,
// so the two never disagree. Every public setup is strictly for public or synthetic drafts only.
import type { ModelProfile } from "./reviewApi";

export function inputGuide(profile?: ModelProfile | null): string {
  const names = profile ? `${profile.sentence.name}·${profile.decision.name}` : "";
  switch (profile?.kind) {
    case "local":
      return "공개된 자료나 가상 정책 문안만 넣으세요. 발표 전 비공개 문안과 개인정보는 넣지 마세요(로컬 주소로 연결되며, 기관 내부 처리 여부와 별도 활용은 설치 담당자 확인·기관 자체 보안심사가 필요합니다).";
    case "korean":
    case "unavailable":
      return "이 구성은 사용할 수 없습니다. 업스테이지 한국 주소는 별도 승인이 필요하며 현재 비활성입니다. 설치 담당자에게 사용 가능한 설정을 확인하세요.";
    case "mock":
      return "모의 실행입니다. 공개·가상 문안만 넣으세요. 문안을 어디에도 보내지 않으며 결과는 실제 AI 추론이 아닙니다.";
    case "global":
      return `공개된 자료나 가상 정책 문안만 넣으세요. 발표 전 비공개 문안과 개인정보는 넣지 마세요. 문안은 해외 API(${names})로 전송됩니다.`;
    default:
      return "공개된 자료나 가상 정책 문안만 넣으세요. 발표 전 비공개 문안과 개인정보는 넣지 마세요. 연결된 모델 API로 전송됩니다(일부 해외 전송 포함 가능).";
  }
}

export function shortGuide(profile?: ModelProfile | null): string {
  switch (profile?.kind) {
    case "local": return "공개·가상 문안만 · 로컬 주소(내부 처리 확인 필요)";
    case "korean":
    case "unavailable": return "사용 불가 · 설정 확인 필요";
    case "global": return "공개·가상 문안만 · 해외 API";
    case "mock": return "모의 실행 · 전송 없음";
    default: return "공개·가상 문안만 · 혼합 구성";
  }
}
