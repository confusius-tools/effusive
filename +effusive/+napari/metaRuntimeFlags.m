function runtimeFlags = metaRuntimeFlags(saveActive, freezeActive, timeTagsChecked)
% Build the `cf_meta` runtime flag bitmask.
%
% Parameters
% ----------
% saveActive : logical
%     Whether saving is active (controls bit 0).
% freezeActive : logical
%     Whether VSX is currently frozen (controls bit 1).
% timeTagsChecked : logical, default: false
%     Whether the RF time tags are being checked, so the counts in `cf_meta` mean
%     something (controls bit 2).
%
% Returns
% -------
% runtimeFlags : uint32
%     Bitmask of runtime flags to write into `cf_meta` for napari to read.

    if nargin < 3
        timeTagsChecked = false;
    end
    runtimeFlags = uint32(0);
    if saveActive
        runtimeFlags = bitor(runtimeFlags, uint32(1));
    end
    if freezeActive
        runtimeFlags = bitor(runtimeFlags, uint32(2));
    end
    if timeTagsChecked
        runtimeFlags = bitor(runtimeFlags, uint32(4));
    end
end
