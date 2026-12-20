// Exact unsigned 8-bit matrix multiplication for the two fixed FireRedChat turn detectors.
// The host ONNX Runtime owns tokenization, activation quantization and all floating-point operations.
#include "onnxruntime_c_api.h"
#include <arm_neon.h>
#include <arm_sme.h>
#include <array>
#include <cstdint>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <sys/sysctl.h>
#include <vector>

#include <limits>

namespace {
bool has_sme() {
    int feature = 0;
    size_t size = sizeof(feature);
    return sysctlbyname("hw.optional.arm.FEAT_SME", &feature, &size, nullptr, 0) == 0 && feature == 1;
}
__arm_new("za") static int channels() __arm_streaming { return svcntw(); }

// Each 32 x K panel is laid out as K/4 rows of 32 adjacent 4-byte operands.
inline void pack_a(const uint8_t *A, uint8_t *Ap, uint32_t *sums, int M, int K) {
    for (int row = 0; row < M; row += 4) {
        auto src = A + row * K;
        auto out = Ap + (row / 32) * 32 * K + (row % 32) * 4;
        uint32x4_t a0 = {}, a1 = {}, a2 = {}, a3 = {};
        const auto ones = vdupq_n_u8(1);
        for (int i = 0; i < K; i += 16) {
            auto x0 = vld1q_u8(src + i);
            auto x1 = vld1q_u8(src + i + K);
            auto x2 = vld1q_u8(src + i + 2 * K);
            auto x3 = vld1q_u8(src + i + 3 * K);
            a0 = vdotq_u32(a0, x0, ones);
            a1 = vdotq_u32(a1, x1, ones);
            a2 = vdotq_u32(a2, x2, ones);
            a3 = vdotq_u32(a3, x3, ones);
            uint32x4x4_t q = {vreinterpretq_u32_u8(x0), vreinterpretq_u32_u8(x1),
                              vreinterpretq_u32_u8(x2), vreinterpretq_u32_u8(x3)};
            auto dst = reinterpret_cast<uint32_t *>(out + i * 32);
            vst4q_lane_u32(dst, q, 0);
            vst4q_lane_u32(dst + 32, q, 1);
            vst4q_lane_u32(dst + 64, q, 2);
            vst4q_lane_u32(dst + 96, q, 3);
        }
        sums[row] = vaddvq_u32(a0);
        sums[row + 1] = vaddvq_u32(a1);
        sums[row + 2] = vaddvq_u32(a2);
        sums[row + 3] = vaddvq_u32(a3);
    }
}

// B and its zero point are graph constants. Pack once per session and retain the
// centered column sums, so the output correction is AB - za * sum(B - zb) - zb * sum(A).
inline void pack_b(const uint8_t *B, uint8_t *Bp, uint32_t *sums, int K, int N, uint8_t zb) {
    for (int j = 0; j < N; j += 32) {
        uint32_t acc[32] = {};
        for (int k = 0; k < K; k += 4) {
            auto p = Bp + j * K + k * 32;
            for (int r = 0; r < 32; r++) {
                auto src = B + k * N + j + r;
                for (int t = 0; t < 4; t++) {
                    p[4 * r + t] = src[t * N];
                    acc[r] += src[t * N];
                }
            }
        }
        for (int r = 0; r < 32; r++)
            sums[j + r] = acc[r] - K * zb;
    }
}

__arm_new("za") static void mul_sme(const uint8_t *A, const uint8_t *B, const uint32_t *asums,
                                    const uint32_t *bsums, int32_t *C, int M, int K, int N, uint32_t za,
                                    uint32_t zb) __arm_streaming {
    const auto pg = svptrue_b8();
    const auto pw = svptrue_b32();
    // The four ZA tiles form a 32x32 block. Each outer product consumes four
    // adjacent bytes along K. Modular corrections are exact for K <= 3072.
    for (int j = 0; j < N; j += 32)
        for (int i = 0; i < M; i += 32) {
            svzero_za();
            auto a = A + i * K;
            auto b = B + j * K;
#pragma clang loop unroll_count(4)
            for (int k = 0; k < K; k += 4) {
                auto a0 = svld1_u8(pg, a + k * 32);
                auto a1 = svld1_u8(pg, a + k * 32 + 64);
                auto b0 = svld1_u8(pg, b + k * 32);
                auto b1 = svld1_u8(pg, b + k * 32 + 64);
                svmopa_za32_u8_m(0, pg, pg, a0, b0);
                svmopa_za32_u8_m(1, pg, pg, a0, b1);
                svmopa_za32_u8_m(2, pg, pg, a1, b0);
                svmopa_za32_u8_m(3, pg, pg, a1, b1);
            }
            const auto bx = svmul_n_u32_x(pw, svld1_u32(pw, bsums + j), za);
            const auto by = svmul_n_u32_x(pw, svld1_u32(pw, bsums + j + 16), za);
            for (int t = 0; t < 16; t++) {
                auto s0 = svread_hor_za32_u32_m(svdup_u32(0), pw, 0, t);
                auto s1 = svread_hor_za32_u32_m(svdup_u32(0), pw, 1, t);
                auto s2 = svread_hor_za32_u32_m(svdup_u32(0), pw, 2, t);
                auto s3 = svread_hor_za32_u32_m(svdup_u32(0), pw, 3, t);
                auto ax = asums[i + t] * zb;
                auto ay = asums[i + t + 16] * zb;
                auto dest = C + (i + t) * N + j;
                svst1_s32(pw, dest,
                          svreinterpret_s32_u32(svsub_n_u32_x(pw, svsub_u32_x(pw, s0, bx), ax)));
                svst1_s32(pw, dest + 16,
                          svreinterpret_s32_u32(svsub_n_u32_x(pw, svsub_u32_x(pw, s1, by), ax)));
                svst1_s32(pw, dest + 16 * N,
                          svreinterpret_s32_u32(svsub_n_u32_x(pw, svsub_u32_x(pw, s2, bx), ay)));
                svst1_s32(pw, dest + 16 * N + 16,
                          svreinterpret_s32_u32(svsub_n_u32_x(pw, svsub_u32_x(pw, s3, by), ay)));
            }
        }
}

struct Kernel {
    const OrtApi &api;
    int k = 0, n = 0;
    uint8_t zb = 0;
    std::vector<uint8_t> packed;
    std::vector<uint32_t> sums;
    void check(OrtStatus *status) const {
        if (!status) return;
        std::string msg(api.GetErrorMessage(status));
        api.ReleaseStatus(status);
        throw std::runtime_error(msg);
    }
    const uint8_t *data(const OrtValue *tensor) const {
        void *ptr = nullptr;
        check(api.GetTensorMutableData(const_cast<OrtValue *>(tensor), &ptr));
        return static_cast<uint8_t *>(ptr);
    }
    const OrtValue *weight(const OrtKernelInfo *info, int i) const {
        int is_const = 0;
        const OrtValue *value = nullptr;
        check(api.KernelInfoGetConstantInput_tensor(info, i, &is_const, &value));
        if (!is_const || !value) throw std::invalid_argument("Expected constant weight");
        return value;
    }
    std::vector<int64_t> dims(const OrtValue *v) const {
        OrtTensorTypeAndShapeInfo *shape = nullptr;
        check(api.GetTensorTypeAndShape(v, &shape));
        std::unique_ptr<OrtTensorTypeAndShapeInfo, decltype(api.ReleaseTensorTypeAndShapeInfo)> owned(
            shape, api.ReleaseTensorTypeAndShapeInfo);
        size_t count = 0;
        check(api.GetDimensionsCount(shape, &count));
        std::vector<int64_t> result(count);
        if (count) check(api.GetDimensions(shape, result.data(), count));
        return result;
    }
    uint8_t scalar(const OrtValue *v) const {
        const auto size = dims(v);
        if (!size.empty() && !(size.size() == 1 && size[0] == 1))
            throw std::invalid_argument("Expected scalar");
        return *data(v);
    }
    Kernel(const OrtApi &api, const OrtKernelInfo *info) : api(api) {
        const OrtValue *b = weight(info, 1);
        auto shape = dims(b);
        if (shape.size() != 2 || (shape[0] != 768 && shape[0] != 3072) ||
            (shape[1] != 768 && shape[1] != 3072))
            throw std::invalid_argument("Unsupported B shape");
        k = shape[0];
        n = shape[1];
        zb = scalar(weight(info, 3));
        packed.resize(k * n);
        sums.resize(n);
        pack_b(data(b), packed.data(), sums.data(), k, n, zb);
    }
    void run(OrtKernelContext *context) const {
        const OrtValue *a = nullptr;
        const OrtValue *zp = nullptr;
        check(api.KernelContext_GetInput(context, 0, &a));
        check(api.KernelContext_GetInput(context, 2, &zp));
        auto s = dims(a);
        if (s.size() != 3 || s[0] != 1 || s[1] != 128 || s[2] != k)
            throw std::invalid_argument("Expected [1,128,K] activation");
        s[2] = n;
        OrtValue *output = nullptr;
        check(api.KernelContext_GetOutput(context, 0, s.data(), s.size(), &output));
        if (!output) throw std::runtime_error("Missing output tensor");
        void *result = nullptr;
        check(api.GetTensorMutableData(output, &result));
        const uint8_t za = scalar(zp);
        std::unique_ptr<uint8_t[]> activations(new uint8_t[128 * k]);
        std::array<uint32_t, 128> sums_a;
        pack_a(data(a), activations.get(), sums_a.data(), 128, k);
        mul_sme(activations.get(), packed.data(), sums_a.data(), sums.data(),
                static_cast<int32_t *>(result), 128, k, n, za, zb);
    }
};
OrtCustomOp op_spec() {
    OrtCustomOp op{};
    op.version = ORT_API_VERSION;
    op.GetName = [](const OrtCustomOp *) { return "MacU8MatMul"; };
    op.GetExecutionProviderType = [](const OrtCustomOp *) { return "CPUExecutionProvider"; };
    op.GetInputTypeCount = [](const OrtCustomOp *) -> size_t { return 4; };
    op.GetInputType = [](const OrtCustomOp *, size_t) { return ONNX_TENSOR_ELEMENT_DATA_TYPE_UINT8; };
    op.GetOutputTypeCount = [](const OrtCustomOp *) -> size_t { return 1; };
    op.GetOutputType = [](const OrtCustomOp *, size_t) { return ONNX_TENSOR_ELEMENT_DATA_TYPE_INT32; };
    op.GetInputCharacteristic =
        op.GetOutputCharacteristic = [](const OrtCustomOp *, size_t) { return INPUT_OUTPUT_REQUIRED; };
    op.GetInputMemoryType = [](const OrtCustomOp *, size_t) { return OrtMemTypeDefault; };
    op.CreateKernelV2 = [](const OrtCustomOp *, const OrtApi *api, const OrtKernelInfo *info,
                           void **result) -> OrtStatus * {
        try {
            *result = new Kernel(*api, info);
            return nullptr;
        } catch (const std::exception &e) {
            return api->CreateStatus(ORT_RUNTIME_EXCEPTION, e.what());
        }
    };
    op.KernelComputeV2 = [](void *p, OrtKernelContext *c) -> OrtStatus * {
        auto &k = *static_cast<Kernel *>(p);
        try {
            k.run(c);
            return nullptr;
        } catch (const std::exception &e) {
            return k.api.CreateStatus(ORT_RUNTIME_EXCEPTION, e.what());
        }
    };
    op.KernelDestroy = [](void *p) { delete static_cast<Kernel *>(p); };
    op.GetStartVersion = [](const OrtCustomOp *) { return 1; };
    op.GetEndVersion = [](const OrtCustomOp *) { return std::numeric_limits<int>::max(); };
    return op;
}
} // namespace
extern "C" __attribute__((visibility("default"))) OrtStatus *
RegisterCustomOps(OrtSessionOptions *options, const OrtApiBase *base) {
    const OrtApi *api = base->GetApi(ORT_API_VERSION);
    if (!api) return base->GetApi(1)->CreateStatus(ORT_RUNTIME_EXCEPTION, "ONNX Runtime 1.21 required");
    if (!has_sme() || channels() != 16)
        return api->CreateStatus(ORT_RUNTIME_EXCEPTION, "Unexpected SME vector length");
    static auto op = op_spec();
    // Custom-op domains must outlive every session which uses them.
    static OrtCustomOpDomain *domain = nullptr;
    static std::mutex lock;
    std::lock_guard<std::mutex> guard(lock);
    if (!domain) {
        if (auto *e = api->CreateCustomOpDomain("com.nearmate", &domain)) return e;
        if (auto *e = api->CustomOpDomain_Add(domain, &op)) {
            api->ReleaseCustomOpDomain(domain);
            domain = nullptr;
            return e;
        }
    }
    return api->AddCustomOpDomain(options, domain);
}
